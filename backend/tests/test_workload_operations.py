"""Phase 2 Step 11: controller actions, apply rejections, logs, events and pod terminals."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.api.routes import workloads as routes
from app.modules.kubernetes import client as kclient
from app.modules.kubernetes import rejections, views
from app.modules.workloads import summaries, terminal
from tests.fake_kube import kubeconfig_text
from tests.fake_store import FakeStore
from tests.test_identity import IdentityHarness, identity  # noqa: F401
from tests.test_workloads import DEPLOYMENT, apply, audit_actions, cluster_id, mutation, store  # noqa: F401

API = "/api/v1"
SENTINEL = "hunter2-sentinel-value"
SERVICE = {
    "apiVersion": "v1",
    "kind": "Service",
    "metadata": {"name": "web", "namespace": "default"},
    "spec": {"type": "NodePort", "selector": {"app": "web"}, "ports": [{"port": 80, "nodePort": 40000}]},
}
NODE_PORT_STATUS = {
    "kind": "Status",
    "reason": "Invalid",
    "message": 'Service "web" is invalid: spec.ports[0].nodePort: Invalid value: 40000: provided port is not in '
    "the valid range. The range of valid ports is 30000-32767",
    "details": {
        "causes": [
            {
                "reason": "FieldValueInvalid",
                "field": "spec.ports[0].nodePort",
                "message": "Invalid value: 40000: provided port is not in the valid range. "
                "The range of valid ports is 30000-32767",
            }
        ]
    },
}


def pod(name: str = "web-1", *, containers: Any = None, statuses: Any = None, init: Any = None) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "namespace": "default"},
        "spec": {
            "containers": containers or [{"name": "app", "image": "busybox"}],
            **({"initContainers": init} if init else {}),
        },
        "status": statuses or {"containerStatuses": [{"name": "app", "state": {"running": {}}}]},
    }


# ----------------------------------------------------------------------------- rejection explanations


class TestRejections:
    def test_node_port_range_is_explained_without_the_submitted_value(self) -> None:
        explained = rejections.explain(json.dumps(NODE_PORT_STATUS).encode())
        assert explained["causes"] == [
            {
                "field": "spec.ports[0].nodePort",
                "reason": "FieldValueInvalid",
                "message": "outside the cluster's valid node port range (30000-32767)",
            }
        ]
        assert "40000" not in json.dumps(explained)

    def test_echoed_secret_values_never_pass_through(self) -> None:
        body = {
            "message": f'Secret "db" is invalid: data[password]: Invalid value: "{SENTINEL}": bad',
            "details": {
                "causes": [
                    {
                        "reason": "FieldValueInvalid",
                        "field": "data[password]",
                        "message": f'Invalid value: "{SENTINEL}": a valid config key must consist of ...',
                    },
                    {"reason": "FieldValueTooLong", "field": f"x{SENTINEL}" * 40, "message": SENTINEL},
                ]
            },
        }
        explained = rejections.explain(json.dumps(body))
        assert SENTINEL not in json.dumps(explained)
        assert explained["causes"][0] == {
            "field": "data[password]",
            "reason": "FieldValueInvalid",
            "message": "the value is invalid",
        }
        assert explained["causes"][1]["field"] is None and explained["causes"][1]["message"] == "the value is too long"

    def test_schema_constants_unknown_fields_admission_and_quota(self) -> None:
        explained = rejections.explain(
            {
                "message": 'strict decoding error: unknown field "spec.replica" and admission webhook '
                '"policy.example.com" denied the request: no; exceeded quota: team-quota, requested: x',
                "details": {
                    "causes": [
                        {
                            "reason": "FieldValueNotSupported",
                            "field": "spec.strategy.type",
                            "message": 'Unsupported value: "Fast": supported values: "Recreate", "RollingUpdate"',
                        },
                        {"reason": "FieldValueInvalid", "field": "spec.selector", "message": "field is immutable"},
                    ]
                },
            }
        )
        messages = [c["message"] for c in explained["causes"]]
        assert messages == [
            "not a supported value (supported: Recreate, RollingUpdate)",
            "cannot be changed after creation",
            "unknown field (not in this API version's schema)",
        ]
        assert "Fast" not in json.dumps(explained)
        assert explained["admission"] == {"kind": "webhook", "name": "policy.example.com"}
        assert explained["quota"] == "team-quota"
        summary = rejections.summary(explained, limit=2)
        assert "spec.strategy.type: not a supported value" in summary and "1 more" in summary
        assert "denied by admission webhook policy.example.com" in summary

    def test_malformed_bodies_reduce_to_nothing(self) -> None:
        for raw in (b"not json", b"[]", b'{"details": []}', b'{"details": {"causes": ["x", 3]}}', None):
            assert rejections.explain(raw) == {"causes": []}


class TestApplyRejection:
    def test_rejection_after_a_passing_dry_run_names_field_and_reason(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = store.request

        def refuse_real_write(method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
            params = kwargs.get("params") or {}
            if "/services" in path and method in {"PATCH", "POST"} and params.get("dryRun") != "All":
                return 422, json.dumps(NODE_PORT_STATUS).encode()
            return original(method, path, **kwargs)

        monkeypatch.setattr(store, "request", refuse_real_write)
        body = {"manifest": json.dumps(SERVICE), "dry_run": True, "namespace": "default"}
        review = client.post(f"{API}/clusters/{cluster_id}/apply", json=body)
        assert review.status_code == 200 and review.json()["ok"], review.text  # the dry run passed
        body.update(dry_run=False, review_id=review.json()["review_id"], confirm="APPLY")
        result = client.post(f"{API}/clusters/{cluster_id}/apply", json=body)
        assert result.status_code == 200
        row = result.json()["results"][0]
        assert row["action"] == "error" and row["applied"] is False
        assert "spec.ports[0].nodePort: outside the cluster's valid node port range (30000-32767)" in row["error"]
        assert row["causes"] == [
            {
                "field": "spec.ports[0].nodePort",
                "reason": "FieldValueInvalid",
                "message": "outside the cluster's valid node port range (30000-32767)",
            }
        ]
        assert "40000" not in result.text
        audit = client.get(f"{API}/audit-events", params={"action": "kubernetes.apply"}).json()["items"]
        assert audit and "40000" not in json.dumps(audit) and "nodePort" not in json.dumps(audit)

    def test_rejected_secret_review_withholds_echoed_values(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        original = store.request

        def refuse(method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
            if "/secrets" in path and method in {"PATCH", "POST"}:
                status = {
                    "message": f'Secret "db" is invalid: data[token]: Invalid value: "{SENTINEL}"',
                    "details": {
                        "causes": [
                            {
                                "reason": "FieldValueTooLong",
                                "field": "data[token]",
                                "message": f'Invalid value: "{SENTINEL}": must be no more than 1048576 bytes',
                            }
                        ]
                    },
                }
                return 422, json.dumps(status).encode()
            return original(method, path, **kwargs)

        monkeypatch.setattr(store, "request", refuse)
        secret = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": "db", "namespace": "default"},
            "stringData": {"token": SENTINEL},
        }
        response = client.post(
            f"{API}/clusters/{cluster_id}/apply", json={"manifest": json.dumps(secret), "dry_run": True}
        )
        assert response.status_code == 422
        assert SENTINEL not in response.text
        error = response.json()["error"]
        assert "data[token]: must be no more than 1048576 bytes" in error["message"]
        assert error["details"]["fields"] == ["data[token]"]


# ----------------------------------------------------------------------------- controller actions


def hpa(target_kind: str, target: str, *, platform: bool = False) -> dict[str, Any]:
    labels = {"app.kubernetes.io/managed-by": "kubernetes-platform" if platform else "keda"}
    return {
        "apiVersion": "autoscaling/v2",
        "kind": "HorizontalPodAutoscaler",
        "metadata": {"name": f"{target}-scaler", "namespace": "default", "labels": labels},
        "spec": {
            "scaleTargetRef": {"apiVersion": "apps/v1", "kind": target_kind, "name": target},
            "minReplicas": 2,
            "maxReplicas": 6,
        },
        "status": {
            "currentReplicas": 3,
            "desiredReplicas": 4,
            "conditions": [{"type": "ScalingLimited", "status": "True", "reason": "TooFewReplicas"}],
        },
    }


class TestControllerActions:
    def test_autoscaler_conflicts_are_visible_and_refuse_direct_scaling(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        store.put(hpa("Deployment", "web"))
        store.put(hpa("Deployment", "other"))
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()
        assert detail["autoscalers"] == [
            {
                "name": "web-scaler",
                "uid": detail["autoscalers"][0]["uid"],
                "managed_by_platform": False,
                "minimum": 2,
                "maximum": 6,
                "current_replicas": 3,
                "desired_replicas": 4,
                "able_to_scale": None,
                "scaling_limited": True,
                "limited_reason": "TooFewReplicas",
            }
        ]
        assert detail["scaling_policy"] is None
        path = "/apis/apps/v1/namespaces/default/deployments/web"
        refused = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/resources/deployments/default/web/scale", json={"replicas": 9}
        )
        assert refused.status_code == 409
        assert "web-scaler manages these replicas (2-6)" in refused.json()["error"]["message"]
        assert store.objects[path]["spec"]["replicas"] == 2
        # A second (platform) autoscaler for the same Deployment would fight the first.
        policy = mutation(
            client,
            "PUT",
            f"{API}/clusters/{cluster_id}/deployments/default/web/scaling-policy",
            json={"minimum": 1, "maximum": 3, "metric": "cpu", "target_utilization": 50},
        )
        assert policy.status_code == 409 and "already targets this Deployment" in policy.json()["error"]["message"]
        assert not any("kplatform-web" in key for key in store.objects)

    def test_unreadable_autoscalers_refuse_scaling_without_writing(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        original = store.request

        def failing(method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
            if "horizontalpodautoscalers" in path:
                return 500, b'{"message": "etcd timeout"}'
            return original(method, path, **kwargs)

        monkeypatch.setattr(store, "request", failing)
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()
        assert detail["coverage"]["sources"]["scaling_policy"]["state"] == "unavailable"
        before = len(store.requests)
        refused = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/resources/deployments/default/web/scale", json={"replicas": 3}
        )
        assert refused.status_code == 409 and "Could not confirm" in refused.json()["error"]["message"]
        assert not [r for r in store.requests[before:] if r[0] == "PATCH"]

    def test_results_report_generation_and_stale_retries_do_no_duplicate_work(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        path = "/apis/apps/v1/namespaces/default/deployments/web"
        meta = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()["object"]["metadata"]
        body = {"expected_target": {"uid": meta["uid"], "resource_version": meta["resourceVersion"]}}
        url = f"{API}/clusters/{cluster_id}/resources/deployments/default/web/restart"
        first = client.post(url, json=body)
        assert first.status_code == 200
        assert first.json()["generation"] == store.objects[path]["metadata"]["generation"]
        assert first.json()["observed_generation"] is None  # not yet observed by the controller
        stamp = store.objects[path]["spec"]["template"]["metadata"]["annotations"]["kubectl.kubernetes.io/restartedAt"]
        retry = client.post(url, json=body)  # the same request after an uncertain outcome
        assert retry.status_code == 409 and "refresh" in retry.json()["error"]["message"]
        assert (
            store.objects[path]["spec"]["template"]["metadata"]["annotations"]["kubectl.kubernetes.io/restartedAt"]
            == stamp
        )
        assert audit_actions(client).count("deployment.restart") == 1
        failed = [
            e for e in client.get(f"{API}/audit-events", params={"action": "workload.mutation.failed"}).json()["items"]
        ]
        assert failed == []  # refused before any write: nothing was attempted

    def test_run_now_retry_returns_the_same_job(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        store.put(
            {
                "apiVersion": "batch/v1",
                "kind": "CronJob",
                "metadata": {"name": "nightly", "namespace": "default"},
                "spec": {"schedule": "0 3 * * *", "jobTemplate": {"spec": {"template": {"spec": {}}}}},
            }
        )
        cron = "/apis/batch/v1/namespaces/default/cronjobs/nightly"
        meta = store.objects[cron]["metadata"]
        body = {
            "expected_target": {"uid": meta["uid"], "resource_version": meta["resourceVersion"]},
            "run_token": "abcd1234",
        }
        url = f"{API}/clusters/{cluster_id}/cronjobs/default/nightly/trigger"
        first = client.post(url, json=body).json()
        assert first["job"] == "nightly-manual-abcd1234" and first["repeated"] is False
        # The controller records the run in the CronJob status, so a retry's target is stale.
        store.objects[cron]["metadata"]["resourceVersion"] = "9999"
        again = client.post(url, json=body)
        assert again.status_code == 200 and again.json()["repeated"] is True
        assert again.json()["uid"] == first["uid"]
        jobs = [k for k in store.objects if "/jobs/" in k]
        assert jobs == ["/apis/batch/v1/namespaces/default/jobs/nightly-manual-abcd1234"]
        assert audit_actions(client).count("cronjob.trigger") == 1
        # A new run with the stale target is refused; a foreign Job holding the name is never adopted.
        assert client.post(url, json={**body, "run_token": "efgh5678"}).status_code == 409
        store.put(
            {
                "apiVersion": "batch/v1",
                "kind": "Job",
                "metadata": {"name": "nightly-manual-zzzz9999", "namespace": "default"},
            }
        )
        assert client.post(url, json={**body, "run_token": "zzzz9999"}).status_code == 409
        assert client.post(url, json={**body, "run_token": "BAD"}).status_code == 422


def test_viewer_actions_are_denied_by_the_server(identity: IdentityHarness) -> None:
    fake = FakeStore()
    fake.put({**DEPLOYMENT, "metadata": {**DEPLOYMENT["metadata"], "resourceVersion": "5"}})
    fake.put(pod())
    fake.logs["/api/v1/namespaces/default/pods/web-1/log"] = "hello\n"
    kclient.set_client_factory(fake.factory)
    try:
        headers = {**identity.bearer(), "X-Project-ID": str(identity.project_id)}
        created = identity.client.post(
            f"{API}/clusters/import", headers=headers, json={"name": "actions", "kubeconfig": kubeconfig_text()}
        )
        base = f"{API}/clusters/{created.json()['cluster_id']}"
        identity.role("viewer")
        meta = fake.objects["/apis/apps/v1/namespaces/default/deployments/web"]["metadata"]
        guard = {"expected_target": {"uid": meta["uid"], "resource_version": meta["resourceVersion"]}}
        for path, body in (
            ("/resources/deployments/default/web/scale", {**guard, "replicas": 3}),
            ("/resources/deployments/default/web/restart", guard),
            ("/deployments/default/web/rollback", {**guard, "revision": 1}),
            ("/cronjobs/default/web/trigger", guard),
            ("/cronjobs/default/web/suspend", {**guard, "suspend": True}),
        ):
            assert identity.client.post(base + path, headers=headers, json=body).status_code == 403, path
        assert not [r for r in fake.requests if r[0] in {"PATCH", "POST", "PUT", "DELETE"}]
        # Viewers read logs and events; an expired login reads nothing.
        logs = identity.client.get(base + "/pods/default/web-1/logs", headers=headers)
        assert logs.status_code == 200 and logs.text == "hello\n"
        expired = {**identity.bearer(exp=1), "X-Project-ID": str(identity.project_id)}
        assert identity.client.get(base + "/pods/default/web-1/logs", headers=expired).status_code == 401
        with identity.client.stream("GET", base + "/pods/default/web-1/logs/stream", headers=expired) as stream:
            assert stream.status_code == 401
    finally:
        kclient.set_client_factory(None)


# ----------------------------------------------------------------------------- logs


CRASHED = {
    "containerStatuses": [
        {
            "name": "app",
            "restartCount": 2,
            "state": {"waiting": {"reason": "CrashLoopBackOff"}},
            "lastState": {"terminated": {"exitCode": 1}},
        },
        {"name": "sidecar", "state": {"waiting": {"reason": "ContainerCreating"}}},
    ],
    "initContainerStatuses": [{"name": "setup", "state": {"terminated": {"exitCode": 0}}}],
}


class TestLogs:
    def logs(self, client: TestClient, cluster_id: str, name: str = "web-1", **params: Any) -> Any:
        return client.get(f"{API}/clusters/{cluster_id}/pods/default/{name}/logs", params=params)

    def test_container_choices_previous_and_not_started_states(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        store.put(
            pod(
                containers=[{"name": "app"}, {"name": "sidecar"}],
                init=[{"name": "setup"}],
                statuses=CRASHED,
            )
        )
        path = "/api/v1/namespaces/default/pods/web-1/log"
        store.logs[path] = "out\n"
        # Several containers: the server never lets Kubernetes pick one.
        choose = self.logs(client, cluster_id)
        assert choose.status_code == 422 and choose.json()["error"]["details"]["log_state"] == "choose_container"
        unknown = self.logs(client, cluster_id, container="other")
        assert unknown.status_code == 422 and unknown.json()["error"]["details"]["log_state"] == "unknown_container"
        previous = self.logs(client, cluster_id, container="app", previous=True, timestamps=True, tail=20)
        assert previous.status_code == 200 and previous.headers["x-log-container"] == "app"
        assert previous.headers["x-log-truncated"] == "false"
        _, _, params = store.requests[-1]
        assert params["container"] == "app" and params["previous"] == "true" and params["timestamps"] == "true"
        assert params["tailLines"] == 20
        no_previous = self.logs(client, cluster_id, container="setup", previous=True)
        assert no_previous.status_code == 409 and no_previous.json()["error"]["details"]["log_state"] == "no_previous"
        init = self.logs(client, cluster_id, container="setup")
        assert init.status_code == 200 and store.requests[-1][2]["container"] == "setup"
        waiting = self.logs(client, cluster_id, container="sidecar")
        assert waiting.status_code == 409 and waiting.json()["error"]["details"]["log_state"] == "not_started"
        assert "ContainerCreating" in waiting.json()["error"]["message"]

    def test_replaced_denied_unavailable_and_truncated_logs(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created = store.put(pod())
        replaced = self.logs(client, cluster_id, uid="uid-old")
        assert replaced.status_code == 409 and replaced.json()["error"]["details"]["log_state"] == "replaced"
        path = "/api/v1/namespaces/default/pods/web-1/log"
        store.logs[path] = "x" * kclient_limit()
        full = self.logs(client, cluster_id, uid=created["metadata"]["uid"])
        assert full.status_code == 200 and full.headers["x-log-truncated"] == "true"
        original = store.request
        reply: dict[str, Any] = {}

        def log_failure(method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
            if path.endswith("/log"):
                return reply["status"], b'{"message": "node-7 /var/log/pods/secret-path unavailable"}'
            return original(method, path, **kwargs)

        monkeypatch.setattr(store, "request", log_failure)
        reply["status"] = 400
        unavailable = self.logs(client, cluster_id)
        assert unavailable.status_code == 409
        assert unavailable.json()["error"]["details"]["log_state"] == "unavailable"
        assert "secret-path" not in unavailable.text

    def test_runtime_removed_logs_are_states_not_log_text(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        # Live finding (Step 11 Level 1): for a stopped crash-looping container, the kubelet
        # answers previous=true with 200 and this message because the older instance is gone.
        store.put(pod(containers=[{"name": "app"}], statuses=CRASHED))
        path = "/api/v1/namespaces/default/pods/web-1/log"
        store.logs[path] = "unable to retrieve container logs for containerd://62c3365e52e5bdd8a306e816711a9a0b"
        previous = self.logs(client, cluster_id, container="app", previous=True)
        assert previous.status_code == 409
        assert previous.json()["error"]["details"]["log_state"] == "no_previous"
        assert "containerd://" not in previous.text and "most recent run is its current log" in previous.text
        store.logs[path] = (
            'failed to try resolving symlinks in path "/var/log/pods/x/app/1.log": '
            "lstat /var/log/pods/x: no such file or directory"
        )
        current = self.logs(client, cluster_id, container="app")
        assert current.status_code == 409 and current.json()["error"]["details"]["log_state"] == "unavailable"
        assert "/var/log/pods" not in current.text
        # Real output that merely contains such a line is still the container's log.
        store.logs[path] = (
            "app tick 1\nunable to retrieve container logs for containerd://62c3365e52e5bdd8a306e816711a9a0b\n"
        )
        mixed = self.logs(client, cluster_id, container="app")
        assert mixed.status_code == 200 and mixed.text.startswith("app tick 1")

    def test_empty_log_is_not_an_error(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        store.put(pod())
        empty = self.logs(client, cluster_id)
        assert empty.status_code == 200 and empty.text == ""

    def test_follow_honors_tail_and_timestamps_and_reports_its_container(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        store.put(pod())
        store.logs["/api/v1/namespaces/default/pods/web-1/log"] = "a\nb\n"
        seen: list[Any] = []
        original = store.stream

        def recording(path: str, params: Any = None) -> Any:
            seen.append(params)
            return original(path, params)

        store.stream = recording  # type: ignore[method-assign]
        url = f"{API}/clusters/{cluster_id}/pods/default/web-1/logs/stream"
        with client.stream("GET", url, params={"tail": 7, "timestamps": "false"}) as response:
            body = "".join(response.iter_text())
        assert seen == [{"container": "app", "tailLines": 7, "follow": "true", "timestamps": None}]
        events = parse_sse(body)
        uid = store.objects["/api/v1/namespaces/default/pods/web-1"]["metadata"]["uid"]
        assert events[0] == ("open", {"container": "app", "pod_uid": uid})
        assert events[1:] == [("line", "a"), ("line", "b"), ("end", {"reason": "ended"})]

    def test_follow_refusals_arrive_as_events(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        store.put(pod(statuses={"containerStatuses": [{"name": "app", "state": {"waiting": {"reason": "Pending"}}}]}))
        url = f"{API}/clusters/{cluster_id}/pods/default/web-1/logs/stream"
        with client.stream("GET", url) as response:
            events = parse_sse("".join(response.iter_text()))
        assert events[0][0] == "error" and events[0][1]["log_state"] == "not_started"
        assert events[-1] == ("end", {"reason": "not_started"})

    def test_follow_bounds_lines_bytes_sessions_and_access(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store.put(pod())
        closed: list[bool] = []

        class Upstream:
            ended_by_time = False

            def __init__(self, lines: list[str]) -> None:
                self.lines = lines

            def __iter__(self) -> Any:
                return iter(self.lines)

            def close(self) -> None:
                closed.append(True)

        lines = ["y" * 20_000, "short", "z" * 100]
        store.stream = lambda path, params=None: Upstream(lines)  # type: ignore[method-assign]
        url = f"{API}/clusters/{cluster_id}/pods/default/web-1/logs/stream"
        monkeypatch.setattr(routes, "FOLLOW_MAX_BYTES", 16_500)
        with client.stream("GET", url) as response:
            events = parse_sse("".join(response.iter_text()))
        first, marker = events[1][1], " … [line truncated]"
        assert first.endswith(marker) and len(first) == routes.FOLLOW_MAX_LINE + len(marker)
        assert events[-1] == ("end", {"reason": "limit"}) and closed == [True]

        monkeypatch.setattr(routes, "FOLLOW_MAX_BYTES", 16 * 1024 * 1024)
        monkeypatch.setattr(routes, "RECHECK_SECONDS", -1)
        monkeypatch.setattr(routes, "still_allowed", lambda *args: False)
        with client.stream("GET", url) as response:
            events = parse_sse("".join(response.iter_text()))
        assert [e for e in events if e[0] == "line"] == [] and events[-1] == ("end", {"reason": "access"})
        assert closed == [True, True]

        monkeypatch.setattr(routes, "FOLLOW_SESSIONS_PER_USER", 0)
        with client.stream("GET", url) as response:
            events = parse_sse("".join(response.iter_text()))
        assert events[0][1]["log_state"] == "limit" and closed == [True, True]  # never opened upstream
        assert routes._follow_open == {}


def kclient_limit() -> int:
    from app.modules.workloads.service import MAX_LOG_BYTES

    return MAX_LOG_BYTES


def parse_sse(body: str) -> list[tuple[str, Any]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


def test_log_stream_close_unblocks_and_releases() -> None:
    released: list[str] = []

    class Response:
        def stream(self, size: int) -> Any:
            yield b"one\ntw"
            yield b"o\n" + b"p" * (kclient.MAX_STREAM_LINE_BYTES + 1)
            yield b"tail"

        def shutdown(self) -> None:
            released.append("shutdown")

        def close(self) -> None:
            released.append("close")

        def release_conn(self) -> None:
            released.append("release")

    stream = kclient.LineStream(Response(), max_seconds=60)
    lines = list(stream)
    assert lines[:2] == ["one", "two"] and len(lines[2]) == kclient.MAX_STREAM_LINE_BYTES + 1
    assert lines[3] == "tail" and released == ["shutdown", "close", "release"]
    stream.close()
    assert released == ["shutdown", "close", "release"]  # closing twice is harmless


# ----------------------------------------------------------------------------- events


def test_event_views_do_not_invent_counts_or_sources() -> None:
    legacy = views.event_view({"metadata": {"namespace": "a"}, "reason": "Pulled", "type": "Normal"})
    assert legacy["count"] is None and legacy["source"] is None and legacy["first_seen"] is None
    single = views.event_view({"metadata": {}, "eventTime": "2026-12-14T10:00:00Z", "reportingController": "kubelet"})
    assert single["count"] == 1 and single["source"] == "kubelet" and single["first_seen"] == "2026-12-14T10:00:00Z"
    series = views.event_view(
        {
            "metadata": {},
            "eventTime": "2026-12-14T10:00:00Z",
            "series": {"count": 4, "lastObservedTime": "2026-12-14T10:05:00Z"},
        }
    )
    assert series["count"] == 4 and series["last_seen"] == "2026-12-14T10:05:00Z"


def test_event_failures_distinguish_denied_from_failed(
    client: TestClient,
    store: FakeStore,
    cluster_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store.put(pod())
    original = store.request
    reply: dict[str, int] = {}

    def events(method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
        if path.endswith("/events"):
            if reply["status"] == 403:
                raise kclient.ClusterAuthError("denied", details={"http_status": 403})
            return reply["status"], b'{"message": "boom"}'
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", events)
    url = f"{API}/clusters/{cluster_id}/resources/pods/default/web-1"
    for status, reason in ((403, "denied"), (500, "failed")):
        reply["status"] = status
        detail = client.get(url)
        assert detail.status_code == 200  # the object stays readable
        source = detail.json()["coverage"]["sources"]["events"]
        assert source["state"] == "unavailable" and source["reason"] == reason
        assert detail.json()["summary"]["name"] == "web-1" and detail.json()["events"] == []


def test_container_states_cover_regular_init_and_ephemeral() -> None:
    rows = summaries.container_states(
        {
            "spec": {
                "containers": [{"name": "app"}],
                "initContainers": [{"name": "setup"}],
                "ephemeralContainers": [{"name": "debug"}],
            },
            "status": {
                "containerStatuses": [
                    {
                        "name": "app",
                        "state": {"running": {}},
                        "restartCount": 1,
                        "lastState": {"terminated": {"exitCode": 1}},
                    }
                ],
                "ephemeralContainerStatuses": [{"name": "debug", "state": {"waiting": {"reason": "Pulling"}}}],
            },
        }
    )
    assert [(r["name"], r["type"], r["state"], r["started"], r["previous_logs"]) for r in rows] == [
        ("setup", "init", "unknown", False, False),
        ("app", "regular", "running", True, True),
        ("debug", "ephemeral", "waiting", False, False),
    ]


# ----------------------------------------------------------------------------- terminal


def terminal_close(client: TestClient, url: str, **kwargs: Any) -> tuple[int, str]:
    """A refusal the browser can read: the socket is accepted, then closed with a code and reason.

    A close before accept would reach a real browser only as a failed handshake (code 1006),
    so entering the context here must succeed (Step 11 live finding)."""
    with client.websocket_connect(url, **kwargs) as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    return closed.value.code, closed.value.reason


class TestTerminal:
    def test_target_is_validated_before_a_session_opens(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        store.put(
            pod(
                containers=[{"name": "app"}, {"name": "sidecar"}],
                init=[{"name": "setup"}],
                statuses={
                    "containerStatuses": [
                        {"name": "app", "state": {"running": {}}},
                        {"name": "sidecar", "state": {"terminated": {"reason": "Completed"}}},
                    ],
                    "initContainerStatuses": [{"name": "setup", "state": {"terminated": {}}}],
                },
            )
        )
        base = f"{API}/clusters/{cluster_id}/pods/default"
        cases = [
            (f"{base}/web-1/exec?container=setup", 4422, "init container"),
            (f"{base}/web-1/exec?container=sidecar", 4409, "not running (Completed)"),
            (f"{base}/web-1/exec?container=ghost", 4422, "not part of this Pod"),
            (f"{base}/web-1/exec", 4422, "Choose a container"),
            (f"{base}/web-1/exec?container=app&uid=uid-old", 4409, "replaced"),
            (f"{base}/missing/exec?container=app", 4404, ""),
            (f"{base}/web-1/exec?container=app&uid=bad%20uid", 4400, "invalid pod reference"),
            (f"{API}/clusters/{cluster_id}/pods/kp-shell-{'a' * 32}/web-1/exec", 4403, "Command Center"),
            (f"{API}/clusters/{uuid.uuid4()}/pods/default/web-1/exec?container=app", 4404, ""),
        ]
        for url, code, reason in cases:
            got, why = terminal_close(client, url)
            assert got == code and reason in why, (url, got, why)
        refusals = client.get(f"{API}/audit-events", params={"action": "pod.exec.refused"}).json()["items"]
        assert {e["details"]["reason"] for e in refusals} >= {"unsupported_container", "not_running", "replaced"}
        assert "pod.exec" not in audit_actions(client)

    def test_session_audit_has_identity_and_outcome_only(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        created = store.put(pod())
        seen: dict[str, Any] = {}

        async def bridge(browser: Any, target: Any, namespace: str, name: str, container: str | None) -> str:
            seen["container"] = container
            message = await browser.receive_json()
            await browser.send_json({"type": "output", "data": f"echo {message['data']}"})
            return "exit (Success)"

        monkeypatch.setattr(terminal, "bridge", bridge)
        url = f"{API}/clusters/{cluster_id}/pods/default/web-1/exec?uid={created['metadata']['uid']}"
        with client.websocket_connect(url) as socket:
            socket.send_json({"type": "input", "data": SENTINEL})
            assert socket.receive_json() == {"type": "output", "data": f"echo {SENTINEL}"}
        assert seen["container"] == "app"
        events = client.get(f"{API}/audit-events", params={"limit": 50}).json()["items"]
        session = [e for e in events if e["action"] in {"pod.exec", "pod.exec.end"}]
        assert {e["action"] for e in session} == {"pod.exec", "pod.exec.end"}
        start = next(e for e in session if e["action"] == "pod.exec")
        assert start["details"]["container"] == "app" and start["details"]["pod_uid"] == created["metadata"]["uid"]
        end = next(e for e in session if e["action"] == "pod.exec.end")
        assert end["details"]["outcome"] == "exit (Success)"
        dumped = json.dumps(session)
        assert SENTINEL not in dumped and "token" not in dumped.lower() and "kubeconfig" not in dumped.lower()

    def test_access_change_closes_an_open_session(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store.put(pod())
        cancelled: list[bool] = []

        async def bridge(*args: Any) -> str:
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                cancelled.append(True)
                raise
            return "closed"

        monkeypatch.setattr(terminal, "bridge", bridge)
        monkeypatch.setattr(routes, "TERMINAL_RECHECK_SECONDS", 0.05)
        monkeypatch.setattr(routes, "still_allowed", lambda *args: False)
        url = f"{API}/clusters/{cluster_id}/pods/default/web-1/exec"
        with client.websocket_connect(url) as socket, pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4403 and cancelled == [True]
        end = client.get(f"{API}/audit-events", params={"action": "pod.exec.end"}).json()["items"]
        assert end[0]["details"]["outcome"] == "access revoked"


def test_terminal_frames_ignore_malformed_input() -> None:
    assert terminal.resize_size({"cols": 120, "rows": 40}) == (120, 40)
    assert terminal.resize_size({"cols": 0, "rows": 99_999}) == (1, terminal.MAX_TERMINAL_SIZE)
    for bad in ({"cols": "80", "rows": 24}, {"cols": True, "rows": 2}, {}, {"cols": 1.5, "rows": 2}):
        assert terminal.resize_size(bad) is None


def test_still_allowed_requires_login_permission_and_cluster(identity: IdentityHarness) -> None:
    from starlette.requests import Request

    fake = FakeStore()
    kclient.set_client_factory(fake.factory)
    try:
        headers = {**identity.bearer(), "X-Project-ID": str(identity.project_id)}
        created = identity.client.post(
            f"{API}/clusters/import", headers=headers, json={"name": "recheck", "kubeconfig": kubeconfig_text()}
        )
        cluster = uuid.UUID(created.json()["cluster_id"])
        app = identity.client.app

        def connection(extra: dict[str, str]) -> Request:
            raw = [(k.lower().encode(), v.encode()) for k, v in extra.items()]
            scope = {"type": "http", "app": app, "headers": raw, "method": "GET", "path": "/", "query_string": b""}
            return Request(scope)

        assert routes.still_allowed(connection(headers), "terminal.exec", cluster)
        assert not routes.still_allowed(connection(headers), "terminal.exec", uuid.uuid4())
        expired = {**identity.bearer(exp=1), "X-Project-ID": str(identity.project_id)}
        assert not routes.still_allowed(connection(expired), "terminal.exec", cluster)
        identity.role("viewer")
        assert not routes.still_allowed(connection(headers), "terminal.exec", cluster)
        assert routes.still_allowed(connection(headers), "clusters.read", cluster)
    finally:
        kclient.set_client_factory(None)


def test_logs_and_terminal_respect_reserved_runtimes_and_project_scope(identity: IdentityHarness) -> None:
    from app.db.session import get_session_factory
    from app.modules.organizations.models import Project

    fake = FakeStore()
    reserved = "kp-shell-" + "b" * 32
    fake.put_namespace(reserved)
    fake.put({**pod(), "metadata": {"name": "web-1", "namespace": reserved}})
    fake.put(pod())
    kclient.set_client_factory(fake.factory)
    try:
        headers = {**identity.bearer(), "X-Project-ID": str(identity.project_id)}
        created = identity.client.post(
            f"{API}/clusters/import", headers=headers, json={"name": "scoped", "kubeconfig": kubeconfig_text()}
        )
        base = f"{API}/clusters/{created.json()['cluster_id']}"
        assert identity.client.get(f"{base}/pods/default/web-1/logs", headers=headers).status_code == 200
        before = len(fake.requests)
        assert identity.client.get(f"{base}/pods/{reserved}/web-1/logs", headers=headers).status_code == 403
        with identity.client.stream("GET", f"{base}/pods/{reserved}/web-1/logs/stream", headers=headers) as stream:
            events = parse_sse("".join(stream.iter_text()))
        assert events[0][0] == "error" and events[-1][0] == "end"
        assert not [r for r in fake.requests[before:] if reserved in r[1]]  # refused before reaching Kubernetes
        with get_session_factory()() as session:
            sibling = Project(organization_id=identity.organization_id, slug="logs-sibling", name="Sibling")
            session.add(sibling)
            session.commit()
            sibling_id = sibling.id
        other = {**identity.bearer(), "X-Project-ID": str(sibling_id)}
        assert identity.client.get(f"{base}/pods/default/web-1/logs", headers=other).status_code == 404
        streamed = len(fake.requests)
        with identity.client.stream("GET", f"{base}/pods/default/web-1/logs/stream", headers=other) as stream:
            events = parse_sse("".join(stream.iter_text()))
        # Stream refusals arrive as events; the cluster is not visible from the sibling project.
        assert [name for name, _ in events] == ["error", "end"]
        assert events[0][1] == {"message": "Cluster not found", "log_state": "not_found"}
        assert len(fake.requests) == streamed
        sibling_exec = f"{base}/pods/default/web-1/exec?container=app"
        assert terminal_close(identity.client, sibling_exec, headers=other)[0] == 4404
    finally:
        kclient.set_client_factory(None)
