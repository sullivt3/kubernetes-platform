"""Phase 2: workload summaries, YAML plan/apply, actions, secrets, logs and terminal framing."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient

from app.modules.kubernetes import apply as kapply
from app.modules.kubernetes import client as kclient
from app.modules.kubernetes import security_report
from app.modules.workloads import summaries, terminal
from tests.fake_kube import kubeconfig_text
from tests.fake_store import FakeStore

API = "/api/v1"

DEPLOYMENT = {
    "apiVersion": "apps/v1",
    "kind": "Deployment",
    "metadata": {"name": "web", "namespace": "default", "labels": {"app": "web"}},
    "spec": {
        "replicas": 2,
        "selector": {"matchLabels": {"app": "web"}},
        "template": {
            "metadata": {"labels": {"app": "web"}},
            "spec": {"containers": [{"name": "nginx", "image": "nginx:1.27"}]},
        },
    },
}


# ----------------------------------------------------------------------------- pure logic


class TestSummaries:
    def test_deployment_rollout_states(self) -> None:
        base = {"metadata": {"generation": 3}, "spec": {"replicas": 3}}
        assert summaries.deployment_rollout({**base, "status": {"observedGeneration": 2}})["state"] == "progressing"
        assert (
            "1 of 3 replicas updated"
            in summaries.deployment_rollout(
                {**base, "status": {"observedGeneration": 3, "updatedReplicas": 1, "replicas": 3}}
            )["message"]
        )
        assert summaries.deployment_rollout(
            {**base, "status": {"observedGeneration": 3, "updatedReplicas": 3, "replicas": 4, "availableReplicas": 3}}
        )["message"].startswith("1 old replica")
        done = {"observedGeneration": 3, "updatedReplicas": 3, "replicas": 3, "availableReplicas": 3}
        assert summaries.deployment_rollout({**base, "status": done})["state"] == "complete"
        failed = {
            **done,
            "conditions": [{"type": "Progressing", "reason": "ProgressDeadlineExceeded", "message": "timed out"}],
        }
        assert summaries.deployment_rollout({**base, "status": failed})["state"] == "failed"
        assert summaries.deployment_rollout({**base, "spec": {"paused": True}, "status": done})["state"] == "paused"

    def test_statefulset_and_daemonset_rollout_states(self) -> None:
        def sts(status, strategy=None, replicas=3, generation=2):
            spec = {"replicas": replicas, **({"updateStrategy": strategy} if strategy else {})}
            return {"metadata": {"generation": generation}, "spec": spec, "status": {"observedGeneration": 2, **status}}

        assert summaries.statefulset_rollout(sts({}, generation=3))["state"] == "progressing"
        pending = {"currentRevision": "a", "updateRevision": "b", "updatedReplicas": 1, "readyReplicas": 3}
        rolling = summaries.statefulset_rollout(sts(pending))
        assert rolling == {"state": "progressing", "message": "1 of 3 pods updated"}
        on_delete = summaries.statefulset_rollout(sts(pending, {"type": "OnDelete"}))
        assert on_delete["state"] == "waiting" and "delete the remaining pods" in on_delete["message"]
        partition = {"type": "RollingUpdate", "rollingUpdate": {"partition": 2}}
        held = summaries.statefulset_rollout(sts(pending, partition))
        assert held["state"] == "waiting" and "2 lower ordinal(s) keep the previous template" in held["message"]
        assert (
            summaries.statefulset_rollout(sts({**pending, "updatedReplicas": 0}, partition))["state"] == "progressing"
        )
        done = {"currentRevision": "b", "updateRevision": "b", "updatedReplicas": 3, "readyReplicas": 3}
        assert summaries.statefulset_rollout(sts(done))["state"] == "complete"
        assert summaries.statefulset_rollout(sts({**done, "readyReplicas": 2}))["state"] == "progressing"

        def ds(status, strategy=None, generation=1):
            spec = {"updateStrategy": strategy} if strategy else {}
            return {"metadata": {"generation": generation}, "spec": spec, "status": {"observedGeneration": 1, **status}}

        assert summaries.daemonset_rollout(ds({}, generation=2))["state"] == "progressing"
        none = summaries.daemonset_rollout(ds({"desiredNumberScheduled": 0}))
        assert none["state"] == "waiting" and "No node currently admits" in none["message"]
        partial = {"desiredNumberScheduled": 3, "updatedNumberScheduled": 1, "numberAvailable": 3}
        assert summaries.daemonset_rollout(ds(partial))["state"] == "progressing"
        assert summaries.daemonset_rollout(ds(partial, {"type": "OnDelete"}))["state"] == "waiting"
        ready = {
            "desiredNumberScheduled": 2,
            "updatedNumberScheduled": 2,
            "numberAvailable": 2,
            "numberMisscheduled": 1,
        }
        complete = summaries.daemonset_rollout(ds(ready))
        assert complete["state"] == "complete" and "no longer match" in complete["message"]

    def test_service_exposure_states(self) -> None:
        from datetime import UTC, datetime

        now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

        def svc(spec, status=None, created="2026-12-09T11:50:00Z"):
            meta = {"name": "web", "namespace": "apps", "creationTimestamp": created}
            return {"metadata": meta, "spec": spec, "status": status or {}}

        def pod(name, ready, ports=("http",)):
            conditions = [{"type": "Ready", "status": "True" if ready else "False"}]
            containers = [{"name": "c", "ports": [{"name": n, "containerPort": 8080} for n in ports]}]
            return {
                "metadata": {"name": name},
                "spec": {"containers": containers},
                "status": {"conditions": conditions},
            }

        def eps(*conditions):
            return [{"endpoints": [{"addresses": [f"10.1.0.{i}"], "conditions": c} for i, c in enumerate(conditions)]}]

        base = {"clusterIP": "10.0.0.5", "selector": {"app": "web"}, "ports": [{"port": 80, "targetPort": "http"}]}
        ok = summaries.service_exposure(svc(base), [pod("a", True), pod("b", False)], eps({"ready": True}), [], now)
        assert ok["selection"]["state"] == "ready" and ok["selection"]["message"] == "1 of 2 selected Pod(s) ready"
        assert ok["endpoints"]["state"] == "ready" and ok["endpoints"]["addresses"] == ["10.1.0.0"]
        assert ok["address"]["state"] == "assigned" and "web.apps.svc" in ok["address"]["message"]
        assert ok["selection"]["missing_target_ports"] == []

        none = summaries.service_exposure(svc(base), [], [], [], now)
        assert none["selection"]["state"] == "none" and "app=web" in none["selection"]["message"]
        assert (
            none["endpoints"]["state"] == "none" and "connections to this Service fail" in none["endpoints"]["message"]
        )
        wrong_port = summaries.service_exposure(svc(base), [pod("a", True, ("web",))], [], [], now)
        assert wrong_port["selection"]["missing_target_ports"] == ["http"]
        not_ready = summaries.service_exposure(svc(base), [pod("a", False)], eps({"ready": False}), [], now)
        assert not_ready["selection"]["state"] == "not_ready" and not_ready["endpoints"]["state"] == "not_ready"
        unknown = summaries.service_exposure(svc(base), None, None, None, now)
        assert unknown["selection"]["state"] == "unknown" and unknown["endpoints"]["state"] == "unknown"
        manual = summaries.service_exposure(svc({**base, "selector": {}}), None, [], [], now)
        assert manual["selection"]["state"] == "manual" and "EndpointSlices" in manual["endpoints"]["message"]

        headless = summaries.service_exposure(svc({**base, "clusterIP": "None"}), [], [], [], now)
        assert headless["headless"] and headless["address"]["state"] == "headless"
        external = summaries.service_exposure(
            svc({"type": "ExternalName", "externalName": "db.example.com"}), None, None, None, now
        )
        assert external["address"]["state"] == "external_name" and external["endpoints"]["state"] == "not_applicable"
        node = {**base, "type": "NodePort", "ports": [{"port": 80, "nodePort": 30080}]}
        assert "30080" in summaries.service_exposure(svc(node), [], [], [], now)["address"]["message"]

        lb = {**node, "type": "LoadBalancer"}
        assigned = summaries.service_exposure(
            svc(lb, {"loadBalancer": {"ingress": [{"ip": "203.0.113.7"}]}}), [], [], [], now
        )
        assert assigned["address"] == {**assigned["address"], "state": "assigned", "addresses": ["203.0.113.7"]}
        fresh = summaries.service_exposure(svc(lb, created="2026-12-09T11:59:30Z"), [], [], [], now)
        assert fresh["address"]["state"] == "pending"
        missing = summaries.service_exposure(svc(lb), [], [], [], now)
        assert missing["address"]["state"] == "no_controller" and "MetalLB" in missing["address"]["message"]
        assert "Node ports 30080 still work" in missing["address"]["message"]
        progress = [{"reason": "EnsuringLoadBalancer", "message": "Ensuring load balancer"}]
        assert summaries.service_exposure(svc(lb), [], [], progress, now)["address"]["state"] == "pending"
        failed = [{"reason": "SyncLoadBalancerFailed", "message": "quota exceeded"}]
        result = summaries.service_exposure(svc(lb), [], [], failed, now)["address"]
        assert result["state"] == "failed" and "quota exceeded" in result["message"]
        # Unreadable events never conclude that no controller exists.
        assert summaries.service_exposure(svc(lb), [], [], None, now)["address"]["state"] == "pending"

        services = [
            {"metadata": {"name": "b", "uid": "u2"}, "spec": {"selector": {"app": "web"}, "type": "NodePort"}},
            {"metadata": {"name": "a", "uid": "u1"}, "spec": {"selector": {"app": "web"}, "clusterIP": "None"}},
            {"metadata": {"name": "c"}, "spec": {"selector": {"app": "web", "tier": "db"}}},
            {"metadata": {"name": "d"}, "spec": {}},
        ]
        selecting = summaries.services_selecting(services, {"app": "web", "pod-template-hash": "x"})
        assert [(s["name"], s["type"], s["headless"]) for s in selecting] == [
            ("a", "ClusterIP", True),
            ("b", "NodePort", False),
        ]

    def test_job_outcome_states(self) -> None:
        def job(status=None, **spec):
            return {"spec": {"completions": 2, "backoffLimit": 3, **spec}, "status": status or {}}

        def cond(kind, reason="", message=""):
            return {"conditions": [{"type": kind, "status": "True", "reason": reason, "message": message}]}

        outcome = summaries.job_outcome
        assert outcome(job()) == {"state": "pending", "message": "Waiting for the Job controller to start Pods"}
        running = outcome(job({"startTime": "t", "active": 1, "succeeded": 1}))
        assert running == {"state": "running", "message": "1 active, 1 of 2 succeeded"}
        retrying = outcome(job({"startTime": "t", "failed": 2}))
        assert retrying["state"] == "running" and "Waiting to retry after 2 failure(s)" in retrying["message"]
        assert "2 of 3 retries used" in retrying["message"]
        done = outcome(job({"startTime": "t", "succeeded": 2, **cond("Complete")}))
        assert done == {"state": "succeeded", "message": "2 of 2 completion(s) succeeded"}
        backoff = outcome(job({"failed": 4, **cond("Failed", "BackoffLimitExceeded")}))
        assert backoff["state"] == "failed" and backoff["reason"] == "BackoffLimitExceeded"
        assert backoff["message"] == "Retry limit reached: 4 failed Pod(s) with backoffLimit 3"
        deadline = outcome(job(cond("Failed", "DeadlineExceeded"), activeDeadlineSeconds=60))
        assert deadline["message"] == "Active deadline of 60s exceeded"
        other = outcome(job(cond("Failed", "PodFailurePolicy", "Container exited with 42")))
        assert other["message"] == "Container exited with 42"
        finishing = outcome(job({"active": 1, **cond("FailureTarget", "BackoffLimitExceeded")}))
        assert finishing["state"] == "running" and "remaining Pods are terminating" in finishing["message"]
        assert outcome(job(cond("SuccessCriteriaMet")))["state"] == "running"
        assert outcome(job({"startTime": "t"}, suspend=True))["state"] == "suspended"
        assert outcome(job({"startTime": "t", **cond("Suspended")}))["state"] == "suspended"
        # A "False" condition is not an outcome.
        false = {"startTime": "t", "active": 1, "conditions": [{"type": "Failed", "status": "False"}]}
        assert outcome(job(false))["state"] == "running"

    def test_rows(self) -> None:
        job = {
            "metadata": {"name": "j"},
            "spec": {"completions": 1},
            "status": {"conditions": [{"type": "Failed", "status": "True"}]},
        }
        assert summaries.summarize("jobs", job)["status"] == "Failed"
        svc = {
            "metadata": {"name": "s"},
            "spec": {
                "type": "NodePort",
                "clusterIP": "10.96.0.5",
                "ports": [{"port": 80, "nodePort": 30080, "protocol": "TCP"}],
            },
            "status": {},
        }
        assert summaries.summarize("services", svc)["ports"] == ["80:30080/TCP"]
        legacy_class = {
            "metadata": {"name": "legacy", "annotations": {"storageclass.beta.kubernetes.io/is-default-class": "true"}},
            "provisioner": "nfs.csi.k8s.io",
        }
        assert summaries.summarize("storageclasses", legacy_class)["default"] is True
        secret = {"metadata": {"name": "x"}, "type": "Opaque", "data": {"b": "eA==", "a": "eQ=="}}
        row = summaries.summarize("secrets", secret)
        assert row["keys"] == ["a", "b"] and "eA==" not in json.dumps(row)

    def test_edit_cleaning_and_redaction(self) -> None:
        obj = {
            "kind": "Secret",
            "metadata": {
                "name": "x",
                "uid": "u",
                "resourceVersion": "9",
                "managedFields": [{}],
                "annotations": {summaries.LAST_APPLIED: "{}"},
            },
            "data": {"k": "c2VjcmV0"},
            "status": {},
        }
        cleaned = summaries.clean_for_edit(summaries.redact_secret(obj))
        assert cleaned["data"] == {"k": summaries.REDACTED}
        assert "uid" not in cleaned["metadata"] and "annotations" not in cleaned["metadata"] and "status" not in cleaned
        assert obj["data"]["k"] == "c2VjcmV0"  # original untouched


class TestTerminalFraming:
    def test_exec_url(self) -> None:
        from app.modules.kubernetes.kubeconfig import ResolvedKubeconfig

        target = kclient.ConnectionTarget(ResolvedKubeconfig("c", "https://k8s:6443", "", None, "t", None, None))
        url = terminal.exec_url(target, "demo", "web-1", "nginx", ["/bin/sh", "-c", "exec sh"])
        assert url.startswith("wss://k8s:6443/api/v1/namespaces/demo/pods/web-1/exec?")
        assert "tty=true" in url and "container=nginx" in url and url.count("command=") == 3

    def test_frames(self) -> None:
        assert terminal.encode_input("ls\n") == b"\x00ls\n"
        assert json.loads(terminal.encode_resize(120, 30)[1:]) == {"Width": 120, "Height": 30}
        assert terminal.decode_frame(b"\x01hello") == {"type": "output", "data": "hello"}
        assert terminal.decode_frame(b"\x02oops") == {"type": "output", "data": "oops"}
        assert terminal.decode_frame(b'\x03{"status":"Success"}')["status"] == "Success"
        assert terminal.decode_frame(b"\x01") is None


class TestPlan:
    def test_create_update_unchanged_and_errors(self) -> None:
        store = FakeStore()
        created = kapply.plan_objects(store, [DEPLOYMENT], apply=True)
        assert created[0]["action"] == "create" and created[0]["applied"]
        assert kapply.plan_objects(store, [DEPLOYMENT])[0]["action"] == "unchanged"
        changed = json.loads(json.dumps(DEPLOYMENT))
        changed["spec"]["template"]["spec"]["containers"][0]["image"] = "nginx:1.28"
        plan = kapply.plan_objects(store, [changed])[0]
        assert (
            plan["action"] == "update"
            and "-      - image: nginx:1.27" in plan["diff"]
            and "+      - image: nginx:1.28" in plan["diff"]
        )
        assert (
            store.objects["/apis/apps/v1/namespaces/default/deployments/web"]["spec"]["template"]["spec"]["containers"][
                0
            ]["image"]
            == "nginx:1.27"
        )
        invalid = json.loads(json.dumps(DEPLOYMENT))
        invalid["spec"]["replicas"] = -1
        error = kapply.plan_objects(store, [invalid])[0]
        assert error["action"] == "error" and error["causes"][0]["field"] == "spec.replicas"

    def test_namespace_created_by_manifest(self) -> None:
        store = FakeStore()
        namespace = {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": "demo"}}
        dep = json.loads(json.dumps(DEPLOYMENT))
        dep["metadata"]["namespace"] = "demo"
        plan = kapply.plan_objects(store, [dep, namespace])  # order is fixed by the planner
        assert [p["kind"] for p in plan] == ["Namespace", "Deployment"]
        assert plan[1]["action"] == "create" and "created by this manifest" in plan[1]["note"]
        applied = kapply.plan_objects(store, [dep, namespace], apply=True)
        assert all(p["applied"] for p in applied)

    def test_unknown_kind(self) -> None:
        widget = {"apiVersion": "example.com/v1", "kind": "Widget", "metadata": {"name": "w"}}
        result = kapply.plan_objects(FakeStore(), [widget])[0]
        assert result["action"] == "error" and "does not serve" in result["error"]


# ----------------------------------------------------------------------------- API


@pytest.fixture
def store() -> Iterator[FakeStore]:
    fake = FakeStore()
    kclient.set_client_factory(fake.factory)
    yield fake
    kclient.set_client_factory(None)


@pytest.fixture
def cluster_id(client: TestClient, store: FakeStore) -> str:
    response = client.post(f"{API}/clusters/import", json={"name": "prod", "kubeconfig": kubeconfig_text()})
    assert response.status_code == 202, response.text
    return response.json()["cluster_id"]


def apply(
    client: TestClient, cid: str, manifest: str, dry_run: bool = False, namespace: str = "default"
) -> dict[str, Any]:
    body = {"manifest": manifest, "dry_run": True, "namespace": namespace}
    response = client.post(f"{API}/clusters/{cid}/apply", json=body)
    assert response.status_code == 200, response.text
    if not dry_run:
        body.update(dry_run=False, review_id=response.json()["review_id"], confirm="APPLY")
        response = client.post(f"{API}/clusters/{cid}/apply", json=body)
        assert response.status_code == 200, response.text
    return response.json()


def mutation(client, method, path, **kwargs):
    match = re.search(r"/clusters/([^/]+)/(resources/([^/]+)|deployments|cronjobs)/([^/]+)/([^/?]+)", path)
    if match:
        cid, family, kind, namespace, name = match.groups()
        kind = kind or family
        detail = client.get(f"{API}/clusters/{cid}/resources/{kind}/{namespace}/{name}")
        if detail.status_code == 200:
            meta = detail.json()["object"]["metadata"]
            expected = {"uid": meta["uid"], "resource_version": meta["resourceVersion"]}
            if method == "DELETE" and family.startswith("resources/"):
                kwargs["params"] = {
                    **kwargs.get("params", {}),
                    "expected_uid": expected["uid"],
                    "expected_resource_version": expected["resource_version"],
                }
            else:
                body = kwargs.setdefault("json", {})
                body["expected_target"] = expected
                if path.endswith("/scaling-policy"):
                    if method == "DELETE":
                        body["confirm"] = name
                    policy = detail.json().get("scaling_policy")
                    body["related_target"] = (
                        {"uid": policy["metadata"]["uid"], "resource_version": policy["metadata"]["resourceVersion"]}
                        if policy
                        else None
                    )
    return client.request(method, path, **kwargs)


def audit_actions(client: TestClient) -> list[str]:
    return [e["action"] for e in client.get(f"{API}/audit-events", params={"limit": 50}).json()["items"]]


class TestWorkloadApi:
    def test_deployment_scaling_policy(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        response = mutation(
            client,
            "PUT",
            f"{API}/clusters/{cluster_id}/deployments/default/web/scaling-policy",
            json={
                "minimum": 2,
                "maximum": 8,
                "metric": "cpu",
                "target_utilization": 65,
                "scale_down_stabilization_seconds": 420,
            },
        )
        assert response.status_code == 200, response.text
        hpa = next(value for key, value in store.objects.items() if "/horizontalpodautoscalers/" in key)
        assert hpa["apiVersion"] == "autoscaling/v2"
        assert hpa["spec"]["minReplicas"] == 2 and hpa["spec"]["maxReplicas"] == 8
        assert hpa["spec"]["metrics"][0]["resource"]["target"]["averageUtilization"] == 65
        assert hpa["spec"]["behavior"]["scaleDown"]["stabilizationWindowSeconds"] == 420
        assert "deployment.scaling-policy.create" in audit_actions(client)

        detail = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web")
        assert (
            detail.status_code == 200 and detail.json()["scaling_policy"]["metadata"]["name"] == hpa["metadata"]["name"]
        )

        removed = mutation(client, "DELETE", f"{API}/clusters/{cluster_id}/deployments/default/web/scaling-policy")
        assert removed.status_code == 200 and removed.json()["deleted"]
        assert "deployment.scaling-policy.delete" in audit_actions(client)

    def test_apply_dry_run_then_apply(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        manifest = json.dumps(DEPLOYMENT)
        plan = apply(client, cluster_id, manifest, dry_run=True)
        assert plan["dry_run"] and plan["results"][0]["action"] == "create" and not plan["results"][0]["applied"]
        assert "/apis/apps/v1/namespaces/default/deployments/web" not in store.objects
        assert "kubernetes.apply" not in audit_actions(client)
        result = apply(client, cluster_id, manifest)
        assert result["ok"] and result["results"][0]["applied"]
        assert "kubernetes.apply" in audit_actions(client)

    def test_list_get_and_history(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        dep_uid = store.objects["/apis/apps/v1/namespaces/default/deployments/web"]["metadata"]["uid"]
        for revision, image in ((1, "nginx:1.26"), (2, "nginx:1.27")):
            store.put(
                {
                    "apiVersion": "apps/v1",
                    "kind": "ReplicaSet",
                    "metadata": {
                        "name": f"web-r{revision}",
                        "namespace": "default",
                        "annotations": {"deployment.kubernetes.io/revision": str(revision)},
                        "ownerReferences": [{"kind": "Deployment", "name": "web", "uid": dep_uid}],
                    },
                    "spec": {
                        "template": {
                            "metadata": {"labels": {"app": "web", "pod-template-hash": f"h{revision}"}},
                            "spec": {"containers": [{"name": "nginx", "image": image}]},
                        }
                    },
                    "status": {"replicas": 0},
                }
            )
        store.objects["/apis/apps/v1/namespaces/default/deployments/web"]["metadata"]["annotations"] = {
            "deployment.kubernetes.io/revision": "2"
        }
        store.put(
            {
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": {
                    "name": "web-1",
                    "namespace": "default",
                    "labels": {"app": "web"},
                    "ownerReferences": [
                        {
                            "kind": "ReplicaSet",
                            "name": "web-r2",
                            "uid": store.objects["/apis/apps/v1/namespaces/default/replicasets/web-r2"]["metadata"][
                                "uid"
                            ],
                        }
                    ],
                },
                "spec": {"containers": [{"name": "nginx", "image": "nginx:1.27"}]},
                "status": {"phase": "Running"},
            }
        )

        rows = client.get(f"{API}/clusters/{cluster_id}/resources/deployments").json()["items"]
        assert [(r["name"], r["replicas"], r["images"]) for r in rows] == [("web", 2, ["nginx:1.27"])]
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()
        assert [(h["revision"], h["current"]) for h in detail["history"]] == [(2, True), (1, False)]
        assert [p["name"] for p in detail["pods"]] == ["web-1"]
        assert "uid:" not in detail["yaml"] and "kind: Deployment" in detail["yaml"]
        assert detail["capabilities"] == {"scale": True, "restart": True, "delete": True, "namespaced": True}

        rollback = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/deployments/default/web/rollback", json={"revision": 1}
        )
        assert rollback.status_code == 200 and rollback.json()["images"] == ["nginx:1.26"]
        template = store.objects["/apis/apps/v1/namespaces/default/deployments/web"]["spec"]["template"]
        assert template["spec"]["containers"][0]["image"] == "nginx:1.26"
        assert "pod-template-hash" not in template["metadata"]["labels"]
        current = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/deployments/default/web/rollback", json={"revision": 2}
        )
        assert current.status_code == 409
        assert (
            mutation(
                client, "POST", f"{API}/clusters/{cluster_id}/deployments/default/web/rollback", json={"revision": 9}
            ).status_code
            == 422
        )

    def test_scale_restart_delete(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        path = "/apis/apps/v1/namespaces/default/deployments/web"
        scaled = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/resources/deployments/default/web/scale", json={"replicas": 5}
        ).json()
        assert scaled["replicas"] == 5 and scaled["previous"] == 2 and store.objects[path]["spec"]["replicas"] == 5
        # Request success carries the object generation; the controller's progress is observed separately.
        assert scaled["generation"] == store.objects[path]["metadata"]["generation"]
        assert scaled["observed_generation"] is None
        assert (
            mutation(
                client,
                "POST",
                f"{API}/clusters/{cluster_id}/resources/deployments/default/web/scale",
                json={"replicas": -1},
            ).status_code
            == 422
        )
        assert (
            mutation(
                client,
                "POST",
                f"{API}/clusters/{cluster_id}/resources/configmaps/default/x/scale",
                json={"replicas": 1},
            ).status_code
            == 422
        )
        mutation(client, "POST", f"{API}/clusters/{cluster_id}/resources/deployments/default/web/restart")
        assert "kubectl.kubernetes.io/restartedAt" in store.objects[path]["spec"]["template"]["metadata"]["annotations"]
        url = f"{API}/clusters/{cluster_id}/resources/deployments/default/web"
        assert mutation(client, "DELETE", url).status_code == 428
        assert mutation(client, "DELETE", url, params={"confirm": "web"}).status_code == 204
        assert path not in store.objects
        actions = audit_actions(client)
        assert {"deployment.scale", "deployment.restart", "deployment.delete"} <= set(actions)

    def test_phase6_network_and_storage_resource_views(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        store.put(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "Ingress",
                "metadata": {"name": "web", "namespace": "default"},
                "spec": {
                    "ingressClassName": "nginx",
                    "rules": [{"host": "app.example.test", "http": {"paths": [{"path": "/"}]}}],
                },
                "status": {"loadBalancer": {"ingress": [{"ip": "192.0.2.10"}]}},
            }
        )
        store.put(
            {
                "apiVersion": "networking.k8s.io/v1",
                "kind": "NetworkPolicy",
                "metadata": {"name": "allow-web", "namespace": "default"},
                "spec": {
                    "podSelector": {"matchLabels": {"app": "web"}},
                    "policyTypes": ["Ingress"],
                    "ingress": [{}],
                },
            }
        )
        store.put(
            {
                "apiVersion": "discovery.k8s.io/v1",
                "kind": "EndpointSlice",
                "metadata": {
                    "name": "web-abc",
                    "namespace": "default",
                    "labels": {"kubernetes.io/service-name": "web"},
                },
                "addressType": "IPv4",
                "ports": [{"name": "http", "port": 8080}],
                "endpoints": [
                    {"addresses": ["10.0.0.8"], "conditions": {"ready": True}},
                    {"addresses": ["10.0.0.9"], "conditions": {"ready": False}},
                ],
            }
        )
        store.put(
            {
                "apiVersion": "v1",
                "kind": "PersistentVolume",
                "metadata": {"name": "pv-data"},
                "spec": {
                    "capacity": {"storage": "10Gi"},
                    "accessModes": ["ReadWriteOnce"],
                    "persistentVolumeReclaimPolicy": "Retain",
                    "storageClassName": "fast",
                },
                "status": {"phase": "Available"},
            }
        )
        store.put(
            {
                "apiVersion": "storage.k8s.io/v1",
                "kind": "StorageClass",
                "metadata": {
                    "name": "fast",
                    "annotations": {"storageclass.kubernetes.io/is-default-class": "true"},
                },
                "provisioner": "csi.example.test",
                "allowVolumeExpansion": True,
                "volumeBindingMode": "WaitForFirstConsumer",
            }
        )
        store.put(
            {
                "apiVersion": "storage.k8s.io/v1",
                "kind": "CSIDriver",
                "metadata": {"name": "csi.example.test"},
                "spec": {"attachRequired": True, "volumeLifecycleModes": ["Persistent"]},
            }
        )
        store.put(
            {
                "apiVersion": "gateway.networking.k8s.io/v1",
                "kind": "GatewayClass",
                "metadata": {"name": "public"},
                "spec": {"controllerName": "example.test/gateway-controller"},
                "status": {"conditions": [{"type": "Accepted", "status": "True"}]},
            }
        )
        store.put(
            {
                "apiVersion": "gateway.networking.k8s.io/v1",
                "kind": "Gateway",
                "metadata": {"name": "public", "namespace": "default"},
                "spec": {"gatewayClassName": "public", "listeners": [{"name": "http", "port": 80}]},
                "status": {
                    "addresses": [{"value": "192.0.2.20"}],
                    "conditions": [{"type": "Programmed", "status": "True"}],
                },
            }
        )
        store.put(
            {
                "apiVersion": "gateway.networking.k8s.io/v1",
                "kind": "HTTPRoute",
                "metadata": {"name": "web", "namespace": "default"},
                "spec": {"hostnames": ["app.example.test"], "parentRefs": [{"name": "public"}], "rules": [{}]},
                "status": {
                    "parents": [
                        {
                            "conditions": [
                                {"type": "Accepted", "status": "True"},
                                {"type": "ResolvedRefs", "status": "True"},
                            ]
                        }
                    ]
                },
            }
        )
        store.put(
            {
                "apiVersion": "gateway.networking.k8s.io/v1",
                "kind": "ReferenceGrant",
                "metadata": {"name": "allow-route", "namespace": "services"},
                "spec": {"from": [{}], "to": [{}]},
            }
        )
        store.put(
            {
                "apiVersion": "v1",
                "kind": "PersistentVolumeClaim",
                "metadata": {"name": "app-data", "namespace": "default"},
                "spec": {
                    "accessModes": ["ReadWriteOnce"],
                    "resources": {"requests": {"storage": "1Gi"}},
                    "storageClassName": "fast",
                },
                "status": {"phase": "Bound", "capacity": {"storage": "1Gi"}},
            }
        )
        store.put(
            {
                "apiVersion": "storage.k8s.io/v1",
                "kind": "VolumeAttachment",
                "metadata": {"name": "attach-pv-data"},
                "spec": {
                    "attacher": "csi.example.test",
                    "nodeName": "worker-1",
                    "source": {"persistentVolumeName": "pv-data"},
                },
                "status": {"attached": True},
            }
        )
        store.put(
            {
                "apiVersion": "v1",
                "kind": "ResourceQuota",
                "metadata": {"name": "app-budget", "namespace": "default"},
                "spec": {"hard": {"pods": "10"}},
                "status": {"hard": {"pods": "10"}, "used": {"pods": "3"}},
            }
        )
        store.put(
            {
                "apiVersion": "v1",
                "kind": "LimitRange",
                "metadata": {"name": "app-defaults", "namespace": "default"},
                "spec": {"limits": [{"type": "Container"}]},
            }
        )

        ingress = client.get(f"{API}/clusters/{cluster_id}/resources/ingresses").json()["items"][0]
        assert ingress["hosts"] == ["app.example.test"] and ingress["addresses"] == ["192.0.2.10"]
        policy = client.get(f"{API}/clusters/{cluster_id}/resources/networkpolicies").json()["items"][0]
        assert policy["pod_selector"] == {"app": "web"} and policy["ingress_rules"] == 1
        endpoint = client.get(f"{API}/clusters/{cluster_id}/resources/endpointslices").json()["items"][0]
        assert endpoint["service"] == "web" and endpoint["ready_addresses"] == ["10.0.0.8"]

        volumes = client.get(f"{API}/clusters/{cluster_id}/resources/persistentvolumes").json()["items"]
        assert volumes[0]["namespace"] is None and volumes[0]["capacity"] == "10Gi"
        pv = client.get(f"{API}/clusters/{cluster_id}/resources/persistentvolumes/cluster/pv-data").json()
        assert pv["capabilities"]["namespaced"] is False and pv["summary"]["phase"] == "Available"
        storage_class = client.get(f"{API}/clusters/{cluster_id}/resources/storageclasses/cluster/fast").json()
        assert storage_class["summary"]["default"] and storage_class["summary"]["provisioner"] == "csi.example.test"
        driver = client.get(f"{API}/clusters/{cluster_id}/resources/csidrivers/cluster/csi.example.test").json()
        assert driver["summary"]["attach_required"] is True and driver["capabilities"]["delete"] is False
        gateway_class = client.get(f"{API}/clusters/{cluster_id}/resources/gatewayclasses/cluster/public").json()
        assert gateway_class["summary"]["controller"] == "example.test/gateway-controller"
        gateway = client.get(f"{API}/clusters/{cluster_id}/resources/gateways/default/public").json()
        assert gateway["summary"]["listeners"] == 1 and gateway["summary"]["programmed"] == "True"
        route = client.get(f"{API}/clusters/{cluster_id}/resources/httproutes/default/web").json()
        assert route["summary"]["accepted"] == "True" and route["summary"]["resolved_refs"] == "True"
        grant = client.get(f"{API}/clusters/{cluster_id}/resources/referencegrants/services/allow-route").json()
        assert grant["summary"]["from_count"] == 1 and grant["summary"]["to_count"] == 1
        claim = client.get(f"{API}/clusters/{cluster_id}/resources/persistentvolumeclaims/default/app-data").json()
        assert claim["summary"]["phase"] == "Bound" and claim["summary"]["requested"] == "1Gi"
        attachment = client.get(
            f"{API}/clusters/{cluster_id}/resources/volumeattachments/cluster/attach-pv-data"
        ).json()
        assert attachment["summary"]["attached"] and attachment["capabilities"]["delete"] is False
        quota = client.get(f"{API}/clusters/{cluster_id}/resources/resourcequotas/default/app-budget").json()
        assert quota["summary"]["used"] == ["pods: 3"]
        limit_range = client.get(f"{API}/clusters/{cluster_id}/resources/limitranges/default/app-defaults").json()
        assert limit_range["summary"]["limit_types"] == ["Container"]
        blocked = client.delete(
            f"{API}/clusters/{cluster_id}/resources/csidrivers/cluster/csi.example.test",
            params={"confirm": "csi.example.test"},
        )
        assert blocked.status_code == 422

    def test_security_resource_inspection_is_scoped_and_read_only(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        rbac = "rbac.authorization.k8s.io/v1"
        rules = [{"apiGroups": [""], "resources": ["pods/log"], "verbs": ["get"], "resourceNames": ["web"]}]
        role_ref = {"kind": "ClusterRole", "name": "system:example", "apiGroup": "rbac.authorization.k8s.io"}
        subjects = [{"kind": "ServiceAccount", "name": "web", "namespace": "workloads"}]
        for obj in [
            {
                "apiVersion": rbac,
                "kind": "Role",
                "metadata": {"namespace": "default", "name": "web"},
                "rules": rules,
            },
            {
                "apiVersion": rbac,
                "kind": "Role",
                "metadata": {"namespace": "other", "name": "outside"},
                "rules": [],
            },
            {
                "apiVersion": rbac,
                "kind": "ClusterRole",
                "metadata": {
                    "name": role_ref["name"],
                    "annotations": {
                        "kubectl.kubernetes.io/last-applied-configuration": "previous private configuration",
                    },
                },
                "rules": [{"nonResourceURLs": ["/healthz"], "verbs": ["get"]}],
                "aggregationRule": {"clusterRoleSelectors": [{"matchLabels": {"aggregate": "true"}}]},
            },
            {
                "apiVersion": rbac,
                "kind": "RoleBinding",
                "metadata": {"namespace": "default", "name": "web"},
                "roleRef": role_ref,
                "subjects": subjects,
            },
            {
                "apiVersion": rbac,
                "kind": "ClusterRoleBinding",
                "metadata": {"name": "system:example"},
                "roleRef": role_ref,
                "subjects": subjects,
            },
            {
                "apiVersion": "v1",
                "kind": "ServiceAccount",
                "metadata": {"namespace": "workloads", "name": "web"},
                "automountServiceAccountToken": False,
                "imagePullSecrets": [{"name": "registry"}],
                "secrets": [{"name": "web-token"}],
            },
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"namespace": "workloads", "name": "web-token"},
                "data": {"token": "cHJpdmF0ZQ=="},
            },
        ]:
            store.put(obj)

        base = f"{API}/clusters/{cluster_id}/resources"
        store.requests.clear()
        roles = client.get(f"{base}/roles", params={"namespace": "default"}).json()
        assert [(row["namespace"], row["name"], row["rule_count"]) for row in roles["items"]] == [("default", "web", 1)]
        for kind, namespace, name in [
            ("roles", "default", "web"),
            ("clusterroles", "cluster", "system:example"),
            ("rolebindings", "default", "web"),
            ("clusterrolebindings", "cluster", "system:example"),
            ("serviceaccounts", "workloads", "web"),
        ]:
            response = client.get(f"{base}/{kind}")
            assert response.status_code == 200
            assert any(row["name"] == name for row in response.json()["items"])
            url = f"{base}/{kind}/{namespace}/{quote(name, safe='')}"
            response = client.get(url)
            assert response.status_code == 200, response.text
            detail = response.json()
            assert not detail["capabilities"]["delete"]
            assert detail["summary"]["namespace"] == (None if namespace == "cluster" else namespace)
            if kind.endswith("bindings"):
                assert detail["summary"]["role_kind"] == "ClusterRole"
                assert detail["summary"]["role_name"] == "system:example"
                assert detail["summary"]["subject_count"] == 1
                assert detail["object"]["subjects"] == subjects
            if kind == "clusterroles":
                assert detail["summary"]["aggregated"]
                assert detail["object"]["rules"][0]["nonResourceURLs"] == ["/healthz"]
                assert "previous private configuration" not in response.text
            if kind == "roles":
                assert detail["object"]["rules"] == rules
            if kind == "serviceaccounts":
                assert detail["summary"]["automount_token"] is False
                assert detail["summary"]["image_pull_secrets"] == ["registry"]
                assert "web-token" in detail["yaml"] and "cHJpdmF0ZQ==" not in response.text
            assert client.delete(url, params={"confirm": name}).status_code == 422
        assert ("GET", f"/apis/{rbac}/clusterroles/system%3Aexample", {}) in store.requests
        assert all(
            method == "GET" and "/secrets" not in path and "/events" not in path for method, path, _ in store.requests
        )

        previous_requests = list(store.requests)
        assert client.get(f"{base}/clusterroles/cluster/bad%25name").status_code == 422
        assert store.requests == previous_requests

    def test_security_policy_inventory_reports_labels_and_configuration(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        store.put(
            {
                "apiVersion": "v1",
                "kind": "Namespace",
                "metadata": {
                    "name": "restricted-apps",
                    "labels": {
                        "pod-security.kubernetes.io/enforce": "restricted",
                        "pod-security.kubernetes.io/enforce-version": "v1.30",
                        "pod-security.kubernetes.io/warn-version": "latest",
                        "pod-security.kubernetes.io/audit": "baseline",
                        "unrelated": "not-returned",
                    },
                },
            }
        )
        api = f"{API}/clusters/{cluster_id}"
        store.requests.clear()
        response = client.get(api + "/security/pod-security")
        assert response.status_code == 200, response.text
        assert response.json() == {
            "items": [
                {
                    "namespace": "default",
                    "modes": {mode: {"level": None, "version": None} for mode in ("enforce", "audit", "warn")},
                },
                {
                    "namespace": "restricted-apps",
                    "modes": {
                        "enforce": {"level": "restricted", "version": "v1.30"},
                        "audit": {"level": "baseline", "version": None},
                        "warn": {"level": None, "version": "latest"},
                    },
                },
            ],
            "truncated": False,
        }
        assert [(method, path) for method, path, _ in store.requests] == [("GET", "/api/v1/namespaces")]

        group = "admissionregistration.k8s.io/v1"
        policy = store.put(
            {
                "apiVersion": group,
                "kind": "ValidatingAdmissionPolicy",
                "metadata": {"name": "require-label"},
                "spec": {"validations": [{"expression": "has(object.metadata.labels)"}]},
                "status": {
                    "typeChecking": {
                        "expressionWarnings": [
                            {"fieldRef": "spec.validations[0].expression", "warning": "Example type warning"},
                        ]
                    }
                },
            }
        )
        binding = store.put(
            {
                "apiVersion": group,
                "kind": "ValidatingAdmissionPolicyBinding",
                "metadata": {"name": "check-apps"},
                "spec": {
                    "policyName": "require-label",
                    "validationActions": ["Warn", "Audit"],
                    "paramRef": {"name": "params", "parameterNotFoundAction": "Deny"},
                },
            }
        )
        checks = [
            (
                "validatingadmissionpolicies",
                policy,
                {"failure_policy": "Fail", "validation_count": 1, "warning_count": 1},
            ),
            (
                "validatingadmissionpolicybindings",
                binding,
                {
                    "policy_name": "require-label",
                    "validation_actions": ["Warn", "Audit"],
                },
            ),
        ]
        store.requests.clear()
        for kind, obj, expected in checks:
            reply = client.get(f"{api}/resources/{kind}")
            assert reply.status_code == 200, reply.text
            (row,) = reply.json()["items"]
            assert {key: row[key] for key in expected} == expected
            name = obj["metadata"]["name"]
            url = f"{api}/resources/{kind}/cluster/{name}"
            reply = client.get(url)
            assert reply.status_code == 200, reply.text
            detail = reply.json()
            assert detail["object"]["spec"] == obj["spec"]
            assert "status:" not in detail["yaml"]
            assert not detail["capabilities"]["delete"]
            assert client.delete(url, params={"confirm": name}).status_code == 422
        assert all(method == "GET" and path.startswith(f"/apis/{group}/") for method, path, _ in store.requests)

    def test_velero_backup_and_confirmed_restore(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        path = f"{API}/clusters/{cluster_id}"
        store.put(
            {
                "apiVersion": "velero.io/v1",
                "kind": "BackupStorageLocation",
                "metadata": {"name": "store", "namespace": "velero"},
                "status": {"phase": "Available"},
            }
        )
        params = {"name": "nightly", "location": "store"}
        assert client.post(path + "/backups", json=params).status_code == 202
        assert client.post(path + "/backups", json=params).status_code == 409
        restore = {"name": "recover", "backup": "nightly", "confirm": "wrong"}
        assert client.post(path + "/restores", json=restore).status_code == 428
        restore["confirm"] = "prod"
        assert client.post(path + "/restores", json=restore).status_code == 409
        base = "/apis/velero.io/v1/namespaces/velero"
        store.objects[base + "/backups/nightly"]["status"] = {"phase": "Completed"}
        assert client.post(path + "/restores", json=restore).status_code == 202
        assert store.objects[base + "/restores/recover"]["spec"] == {
            "backupName": "nightly",
            "existingResourcePolicy": "none",
        }
        inventory = client.get(path + "/backups").json()
        assert inventory["backups"][0]["phase"] == "Completed"
        assert inventory["restores"][0]["phase"] == "New"
        store.objects[base + "/backupstoragelocations/store"]["spec"] = {"accessMode": "ReadOnly"}
        assert client.post(path + "/backups", json=params).status_code == 409

    def test_security_report_uses_scoped_rbac_and_declared_configuration(
        self, client: TestClient, store: FakeStore, cluster_id: str
    ) -> None:
        rbac = "rbac.authorization.k8s.io/v1"
        enforce = "pod-security.kubernetes.io/enforce"
        for namespace, level in [("app", "restricted"), ("system-tools", "privileged")]:
            store.put(
                {
                    "apiVersion": "v1",
                    "kind": "Namespace",
                    "metadata": {"name": namespace, "labels": {enforce: level}},
                }
            )
        for namespace, automount in [("default", False), ("app", True)]:
            store.put(
                {
                    "apiVersion": "v1",
                    "kind": "ServiceAccount",
                    "metadata": {"name": "default", "namespace": namespace},
                    "automountServiceAccountToken": automount,
                    "secrets": [{"name": "private-reference"}],
                }
            )
        for kind, name, namespace, rules in [
            ("Role", "reader", "default", [{"apiGroups": [""], "resources": ["secrets"], "verbs": ["get"]}]),
            ("Role", "reader", "app", [{"apiGroups": [""], "resources": ["pods"], "verbs": ["get"]}]),
            ("ClusterRole", "cluster-admin", None, [{"apiGroups": ["*"], "resources": ["*"], "verbs": ["*"]}]),
            ("ClusterRole", "public-discovery", None, [{"nonResourceURLs": ["/api/*"], "verbs": ["get"]}]),
        ]:
            meta = {"name": name, **({"namespace": namespace} if namespace else {})}
            store.put({"apiVersion": rbac, "kind": kind, "metadata": meta, "rules": rules})
        for binding, name, namespace, kind, role, group in [
            ("RoleBinding", "broad", "default", "Role", "reader", "system:authenticated"),
            ("RoleBinding", "broad", "app", "Role", "reader", "system:authenticated"),
            ("RoleBinding", "team", "app", "ClusterRole", "cluster-admin", "team"),
            ("RoleBinding", "orphan", "app", "Role", "missing", "team"),
            ("ClusterRoleBinding", "cluster-admin", None, "ClusterRole", "cluster-admin", "system:masters"),
            ("ClusterRoleBinding", "custom-admin", None, "ClusterRole", "cluster-admin", "operators"),
            ("ClusterRoleBinding", "discovery", None, "ClusterRole", "public-discovery", "system:unauthenticated"),
        ]:
            meta = {"name": name, **({"namespace": namespace} if namespace else {})}
            store.put(
                {
                    "apiVersion": rbac,
                    "kind": binding,
                    "metadata": meta,
                    "roleRef": {"kind": kind, "name": role, "apiGroup": "rbac.authorization.k8s.io"},
                    "subjects": [{"kind": "Group", "name": group, "apiGroup": "rbac.authorization.k8s.io"}],
                }
            )
        store.put(
            {
                "apiVersion": "admissionregistration.k8s.io/v1",
                "kind": "ValidatingAdmissionPolicy",
                "metadata": {"name": "policy"},
                "status": {"typeChecking": {"expressionWarnings": [{"warning": "private warning text"}]}},
            }
        )
        store.requests.clear()
        response = client.get(f"{API}/clusters/{cluster_id}/security/report")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        result = response.json()
        assert result["cluster_id"] == cluster_id
        assert result["cluster_name"] == "prod"
        assert result["observed_at"].endswith("Z")
        assert all(row["status"] == "complete" for row in result["coverage"])
        assert [(f["severity"], f["check"], f["namespace"], f["name"]) for f in result["findings"]] == [
            ("high", "rbac.broad-sensitive-binding", "default", "broad"),
            ("high", "rbac.wildcard-binding", None, "custom-admin"),
            ("medium", "admission.expression-warnings", None, "policy"),
            ("medium", "pod-security.enforce-privileged", None, "system-tools"),
            ("medium", "rbac.wildcard-binding", "app", "team"),
            ("info", "pod-security.enforce-unset", None, "default"),
            ("info", "rbac.role-reference-missing", "app", "orphan"),
            ("info", "rbac.wildcard-binding", None, "cluster-admin"),
            ("info", "service-account.default-automount", "app", "default"),
        ]
        assert "private-reference" not in response.text and "private warning text" not in response.text
        assert len(store.requests) == len(security_report.SOURCES)
        assert all(method == "GET" and "/secrets" not in path for method, path, _ in store.requests)

    def test_security_report_keeps_findings_when_coverage_is_incomplete(
        self, client: TestClient, store: FakeStore, cluster_id: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        request = store.request
        rbac = "rbac.authorization.k8s.io/v1"
        store.put(
            {
                "apiVersion": rbac,
                "kind": "RoleBinding",
                "metadata": {"name": "unresolved"},
                "roleRef": {"kind": "Role", "name": "unread", "apiGroup": "rbac.authorization.k8s.io"},
                "subjects": [{"kind": "User", "name": "user"}],
            }
        )
        monkeypatch.setattr(security_report, "MAX_ITEMS", 1)

        def partial(method: str, path: str, **kwargs: Any) -> tuple[int, bytes]:
            if path.endswith("/roles"):
                raise kclient.ClusterAuthError("forbidden")
            if path.endswith("/validatingadmissionpolicies"):
                return 404, b"{}"
            if path.endswith("/serviceaccounts"):
                return 500, b'{"message":"private failure"}'
            if path == "/api/v1/namespaces":
                row = store.objects[path + "/default"]
                return 200, json.dumps({"items": [row], "metadata": {"continue": "next"}}).encode()
            return request(method, path, **kwargs)

        monkeypatch.setattr(store, "request", partial)
        response = client.get(f"{API}/clusters/{cluster_id}/security/report")
        assert response.status_code == 200, response.text
        report = response.json()
        coverage = {row["source"]: (row["status"], row["scanned"]) for row in report["coverage"]}
        assert coverage == {
            "namespaces": ("truncated", 1),
            "serviceaccounts": ("error", 0),
            "roles": ("denied", 0),
            "clusterroles": ("complete", 0),
            "rolebindings": ("complete", 1),
            "clusterrolebindings": ("complete", 0),
            "validatingadmissionpolicies": ("unavailable", 0),
        }
        assert [f["check"] for f in report["findings"]] == ["pod-security.enforce-unset"]
        assert "private failure" not in response.text

    def test_secrets_redacted_and_reveal_audited(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        store.put(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": "db", "namespace": "default"},
                "type": "Opaque",
                "data": {"password": "aHVudGVyMg==", "cert": "/w=="},
            }
        )
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/secrets/default/db")
        assert "aHVudGVyMg==" not in detail.text and "hunter2" not in detail.text
        assert client.get(f"{API}/clusters/{cluster_id}/resources/secrets").json()["items"][0]["keys"] == [
            "cert",
            "password",
        ]
        blocked = client.post(
            f"{API}/clusters/{cluster_id}/apply", json={"manifest": detail.json()["yaml"], "dry_run": True}
        )
        assert blocked.status_code == 422 and "redacted" in blocked.json()["error"]["message"]
        revealed = client.post(f"{API}/clusters/{cluster_id}/secrets/default/db/reveal").json()["values"]
        assert revealed["password"] == {"text": "hunter2", "binary": False} and revealed["cert"]["binary"] is True
        events = client.get(f"{API}/audit-events", params={"action": "secret.reveal"}).json()["items"]
        assert events and events[0]["details"]["keys"] == ["cert", "password"] and "hunter2" not in json.dumps(events)

    def test_cronjob_trigger_and_suspend(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        apply(
            client,
            cluster_id,
            json.dumps(
                {
                    "apiVersion": "batch/v1",
                    "kind": "CronJob",
                    "metadata": {"name": "nightly", "namespace": "default"},
                    "spec": {
                        "schedule": "0 3 * * *",
                        "jobTemplate": {
                            "spec": {
                                "template": {
                                    "spec": {
                                        "restartPolicy": "Never",
                                        "containers": [{"name": "c", "image": "busybox"}],
                                    }
                                }
                            }
                        },
                    },
                }
            ),
        )
        cron_path = "/apis/batch/v1/namespaces/default/cronjobs/nightly"
        store.objects[cron_path]["spec"]["jobTemplate"]["metadata"] = {
            "labels": {"team": "data"},
            "annotations": {"example.com/run": "report"},
        }
        triggered = mutation(client, "POST", f"{API}/clusters/{cluster_id}/cronjobs/default/nightly/trigger").json()
        job = triggered["job"]
        created = store.objects[f"/apis/batch/v1/namespaces/default/jobs/{job}"]
        cron_uid = store.objects[cron_path]["metadata"]["uid"]
        assert triggered["uid"] == created["metadata"]["uid"] and triggered["namespace"] == "default"
        assert triggered["owner"] == {"kind": "CronJob", "name": "nightly", "uid": cron_uid}
        assert created["metadata"]["ownerReferences"][0]["kind"] == "CronJob"
        assert created["metadata"]["labels"] == {"team": "data"}
        assert created["metadata"]["annotations"] == {
            "example.com/run": "report",
            "cronjob.kubernetes.io/instantiate": "manual",
        }
        assert created["spec"]["template"]["spec"]["containers"][0]["image"] == "busybox"
        # The new Job is pending until its controller starts it; acceptance is not success.
        job_detail = client.get(f"{API}/clusters/{cluster_id}/resources/jobs/default/{job}").json()
        assert job_detail["outcome"]["state"] == "pending"
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/cronjobs/default/nightly").json()
        assert [j["name"] for j in detail["jobs"]] == [job]
        assert detail["jobs"][0]["outcome"]["state"] == "pending"
        store.objects[cron_path]["status"] = {"active": [{"kind": "Job", "name": job}]}
        suspended = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/cronjobs/default/nightly/suspend", json={"suspend": True}
        ).json()
        assert suspended == {"suspend": True, "active_jobs": [job]}  # running Jobs are reported, not stopped
        assert store.objects[cron_path]["spec"]["suspend"] is True
        assert f"/apis/batch/v1/namespaces/default/jobs/{job}" in store.objects
        resumed = mutation(
            client, "POST", f"{API}/clusters/{cluster_id}/cronjobs/default/nightly/suspend", json={"suspend": False}
        ).json()
        assert resumed["suspend"] is False and store.objects[cron_path]["spec"]["suspend"] is False
        # Confirmed cleanup removes only the chosen run.
        other = store.put(
            {
                "apiVersion": "batch/v1",
                "kind": "Job",
                "metadata": {
                    "name": "nightly-28000000",
                    "namespace": "default",
                    "ownerReferences": [{"kind": "CronJob", "name": "nightly", "uid": cron_uid, "controller": True}],
                },
                "status": {"startTime": "t", "succeeded": 1, "conditions": [{"type": "Complete", "status": "True"}]},
            }
        )
        url = f"{API}/clusters/{cluster_id}/resources/jobs/default/{job}"
        assert mutation(client, "DELETE", url, params={"confirm": job}).status_code == 204
        assert f"/apis/batch/v1/namespaces/default/jobs/{job}" not in store.objects
        assert store.path_for(other) in store.objects and cron_path in store.objects
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/cronjobs/default/nightly").json()
        assert [(j["name"], j["outcome"]["state"]) for j in detail["jobs"]] == [("nightly-28000000", "succeeded")]

    def test_logs(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        store.put(
            {
                "apiVersion": "v1",
                "kind": "Pod",
                "metadata": {"name": "web-1", "namespace": "default"},
                "spec": {"containers": [{"name": "nginx", "image": "nginx"}]},
                "status": {"containerStatuses": [{"name": "nginx", "state": {"running": {}}}]},
            }
        )
        store.logs["/api/v1/namespaces/default/pods/web-1/log"] = "line one\nline two\n"
        text = client.get(
            f"{API}/clusters/{cluster_id}/pods/default/web-1/logs", params={"container": "nginx", "tail": 50}
        )
        assert text.status_code == 200 and text.text == "line one\nline two\n"
        _method, _path, params = store.requests[-1]
        assert params["container"] == "nginx" and params["tailLines"] == 50
        with client.stream("GET", f"{API}/clusters/{cluster_id}/pods/default/web-1/logs/stream") as response:
            body = "".join(response.iter_text())
        assert body.count("event: line") == 2 and body.rstrip().endswith('event: end\ndata: {"reason": "ended"}')

    def test_input_validation(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        assert client.get(f"{API}/clusters/{cluster_id}/resources/widgets").status_code == 422
        assert client.get(f"{API}/clusters/{cluster_id}/resources/pods/Bad_NS/x").status_code == 422
        assert client.get(f"{API}/clusters/{cluster_id}/resources/pods/default/missing").status_code == 404
        assert (
            client.post(
                f"{API}/clusters/{cluster_id}/apply", json={"manifest": "not: [yaml", "dry_run": True}
            ).status_code
            == 422
        )

    def test_terminal_rejects_foreign_origin(self, client: TestClient, store: FakeStore, cluster_id: str) -> None:
        from starlette.websockets import WebSocketDisconnect

        with (
            pytest.raises(WebSocketDisconnect) as closed,
            client.websocket_connect(
                f"{API}/clusters/{cluster_id}/pods/default/web-1/exec", headers={"origin": "https://evil.example"}
            ),
        ):
            pass
        assert closed.value.code == 4403

    @pytest.mark.parametrize(
        "key,kind,version",
        [
            ("pods", "Pod", "v1"),
            ("deployments", "Deployment", "apps/v1"),
            ("replicasets", "ReplicaSet", "apps/v1"),
            ("statefulsets", "StatefulSet", "apps/v1"),
            ("daemonsets", "DaemonSet", "apps/v1"),
            ("jobs", "Job", "batch/v1"),
            ("cronjobs", "CronJob", "batch/v1"),
            ("services", "Service", "v1"),
            ("configmaps", "ConfigMap", "v1"),
            ("secrets", "Secret", "v1"),
        ],
    )
    def test_core_workspace_identity_and_namespace(self, client, store, cluster_id, key, kind, version):
        for ns in ("default", "other"):
            store.put(
                {
                    "apiVersion": version,
                    "kind": kind,
                    "metadata": {
                        "name": "same-name",
                        "namespace": ns,
                        "resourceVersion": "7",
                        "ownerReferences": [{"kind": "Job", "name": "owner", "uid": "owner-uid"}],
                    },
                }
            )
        url = f"{API}/clusters/{cluster_id}/resources/{key}"
        result = client.get(url, params={"namespace": "other"}).json()
        assert len(result["items"]) == 1 and result["items"][0]["namespace"] == "other"
        assert result["coverage"]["observed_at"] and not result["coverage"]["partial"]
        row = result["items"][0]
        detail = client.get(url + "/other/same-name").json()
        assert detail["summary"]["uid"] == row["uid"] == detail["object"]["metadata"]["uid"]
        assert row["owners"][0]["uid"] == "owner-uid" and row["resource_version"] == "7"
        del store.objects[store.path_for(detail["object"])]
        assert client.get(url + "/other/same-name").status_code == 404
        replacement = store.put(
            {"apiVersion": version, "kind": kind, "metadata": {"namespace": "other", "name": "same-name"}}
        )
        assert replacement["metadata"]["uid"] != row["uid"]

    def test_workspace_related_reads_are_independent_and_partial(self, client, store, cluster_id, monkeypatch):
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        original = kclient.list_items

        def read(api, path, *args, **kwargs):
            if path.endswith("horizontalpodautoscalers"):
                raise kclient.KubernetesAPIError("Scaling policy access denied", http_status=403)
            items, truncated = original(api, path, *args, **kwargs)
            return items, truncated or path.endswith(("pods", "replicasets", "deployments"))

        monkeypatch.setattr(kclient, "list_items", read)
        url = f"{API}/clusters/{cluster_id}/resources/deployments"
        listed = client.get(url).json()
        assert listed["truncated"] and listed["coverage"]["sources"]["objects"]["state"] == "partial"
        response = client.get(url + "/default/web")
        assert response.status_code == 200
        detail = response.json()
        assert detail["summary"]["name"] == "web" and detail["rollout"]
        sources = detail["coverage"]["sources"]
        assert detail["coverage"]["partial"] and sources["scaling_policy"]["state"] == "unavailable"
        assert sources["history"]["truncated"] and sources["pods"]["truncated"]

    def test_workspace_owned_pods_ignore_matching_labels_without_owner(self, client, store, cluster_id):
        apply(client, cluster_id, json.dumps(DEPLOYMENT))
        dep = store.objects["/apis/apps/v1/namespaces/default/deployments/web"]
        rs = store.put(
            {
                "apiVersion": "apps/v1",
                "kind": "ReplicaSet",
                "metadata": {
                    "name": "owned-rs",
                    "ownerReferences": [{"kind": "Deployment", "name": "web", "uid": dep["metadata"]["uid"]}],
                },
            }
        )
        for name, owner in (("owned", rs["metadata"]["uid"]), ("other", "unrelated-rs")):
            store.put(
                {
                    "apiVersion": "v1",
                    "kind": "Pod",
                    "metadata": {
                        "name": name,
                        "labels": {"app": "web"},
                        "ownerReferences": [{"kind": "ReplicaSet", "name": "owned-rs", "uid": owner}],
                    },
                }
            )
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()
        assert [p["name"] for p in detail["pods"]] == ["owned"]
        assert detail["pods"][0]["uid"]


STATEFULSET = {
    "apiVersion": "apps/v1",
    "kind": "StatefulSet",
    "metadata": {"name": "db", "namespace": "default"},
    "spec": {
        "replicas": 2,
        "serviceName": "db",
        "selector": {"matchLabels": {"app": "db"}},
        "updateStrategy": {"type": "OnDelete"},
        "template": {
            "metadata": {"labels": {"app": "db"}},
            "spec": {"containers": [{"name": "db", "image": "postgres:17.2"}]},
        },
        "volumeClaimTemplates": [
            {"metadata": {"name": "data"}, "spec": {"storageClassName": "fast", "accessModes": ["ReadWriteOnce"]}},
            {"metadata": {"name": "wal"}, "spec": {"accessModes": ["ReadWriteOnce"]}},
        ],
    },
    "status": {"observedGeneration": 1, "currentRevision": "a", "updateRevision": "b", "updatedReplicas": 1},
}


def _claim(name: str, phase: str) -> dict[str, Any]:
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": name, "namespace": "default"},
        "spec": {"storageClassName": "fast"},
        "status": {"phase": phase, "capacity": {"storage": "1Gi"}},
    }


class TestStatefulPrerequisites:
    def test_service_detail_reports_selection_endpoints_and_attachment(self, client, store, cluster_id):
        store.put(DEPLOYMENT)
        service = {
            "apiVersion": "v1",
            "kind": "Service",
            "metadata": {"name": "web", "namespace": "default"},
            "spec": {
                "type": "LoadBalancer",
                "clusterIP": "10.0.0.9",
                "selector": {"app": "web"},
                "ports": [{"name": "http", "port": 80, "targetPort": "http", "nodePort": 30080}],
            },
        }
        store.put(service)
        url = f"{API}/clusters/{cluster_id}/resources/services/default/web"
        exposure = client.get(url).json()["exposure"]
        assert exposure["selection"]["state"] == "none" and exposure["endpoints"]["state"] == "none"
        assert exposure["address"]["state"] in {"pending", "no_controller"}
        assert exposure["address"]["node_ports"] == [30080]

        pod = {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "web-1", "namespace": "default", "labels": {"app": "web"}},
            "spec": {"containers": [{"name": "nginx", "ports": [{"name": "http", "containerPort": 8080}]}]},
            "status": {"phase": "Running", "conditions": [{"type": "Ready", "status": "True"}]},
        }
        store.put(pod)
        store.put({**pod, "metadata": {"name": "other", "namespace": "default", "labels": {"app": "db"}}})
        slice_ = {
            "apiVersion": "discovery.k8s.io/v1",
            "kind": "EndpointSlice",
            "metadata": {"name": "web-abc", "namespace": "default", "labels": {"kubernetes.io/service-name": "web"}},
            "endpoints": [{"addresses": ["10.1.0.4"], "conditions": {"ready": True}}],
        }
        store.put(slice_)
        store.put(
            {**slice_, "metadata": {**slice_["metadata"], "name": "x", "labels": {"kubernetes.io/service-name": "x"}}}
        )
        detail = client.get(url).json()
        exposure = detail["exposure"]
        assert [p["name"] for p in exposure["selection"]["pods"]] == ["web-1"]
        assert exposure["selection"]["state"] == "ready" and exposure["selection"]["missing_target_ports"] == []
        assert exposure["endpoints"]["addresses"] == ["10.1.0.4"]
        assert {"pods", "endpoints"} <= set(detail["coverage"]["sources"])

        deployment = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()
        assert [(s["name"], s["type"]) for s in deployment["services"]] == [("web", "LoadBalancer")]

    def test_statefulset_detail_reports_identity_storage_and_retention(self, client, store, cluster_id):
        store.put(STATEFULSET)  # the fake store assigns generation 1, as observed
        url = f"{API}/clusters/{cluster_id}/resources/statefulsets/default/db"
        detail = client.get(url).json()
        stateful = detail["stateful"]
        assert detail["rollout"]["state"] == "waiting" and "OnDelete" in detail["rollout"]["message"]
        assert stateful["service"] == {"name": "db", "state": "missing"}
        assert stateful["update_strategy"] == "OnDelete" and stateful["retention"] is None
        assert [t["class_state"] for t in stateful["templates"]] == ["missing", "no_default"]
        assert stateful["claims"] == []

        service = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "db", "namespace": "default"}}
        store.put({**service, "spec": {"clusterIP": "10.0.0.5", "selector": {"app": "db"}}})
        assert client.get(url).json()["stateful"]["service"]["state"] == "not_headless"
        store.put({**service, "spec": {"clusterIP": "None", "selector": {"app": "other"}}})
        assert client.get(url).json()["stateful"]["service"]["state"] == "selector_mismatch"
        store.put({**service, "spec": {"clusterIP": "None", "selector": {"app": "db"}}})
        store.put(
            {
                "apiVersion": "storage.k8s.io/v1",
                "kind": "StorageClass",
                "metadata": {"name": "fast", "annotations": {"storageclass.kubernetes.io/is-default-class": "true"}},
                "provisioner": "example.com/csi",
            }
        )
        for name, phase in (
            ("data-db-0", "Bound"),
            ("data-db-3", "Bound"),
            ("wal-db-0", "Pending"),
            ("data-other-0", "Bound"),
        ):
            store.put(_claim(name, phase))
        detail = client.get(url).json()
        stateful = detail["stateful"]
        assert stateful["service"]["state"] == "headless"
        assert [(t["name"], t["class_state"], t["default_classes"]) for t in stateful["templates"]] == [
            ("data", "present", []),
            ("wal", "default", ["fast"]),
        ]
        claims = {c["name"]: c for c in stateful["claims"]}
        assert sorted(claims) == ["data-db-0", "data-db-3", "wal-db-0"]  # unrelated StatefulSet's claim excluded
        assert claims["data-db-3"]["beyond_replicas"] and not claims["data-db-0"]["beyond_replicas"]
        assert claims["wal-db-0"]["phase"] == "Pending" and claims["data-db-0"]["capacity"] == "1Gi"
        sources = detail["coverage"]["sources"]
        assert (
            sources["service"]["state"]
            == sources["claims"]["state"]
            == sources["storage_classes"]["state"]
            == "complete"
        )

    def test_statefulset_prerequisite_reads_are_independent(self, client, store, cluster_id, monkeypatch):
        store.put(STATEFULSET)
        original_list, original_get = kclient.list_items, kclient.get_json

        def list_items(api, path, *args, **kwargs):
            if path.endswith("storageclasses"):
                raise kclient.KubernetesAPIError("StorageClass access denied", http_status=403)
            return original_list(api, path, *args, **kwargs)

        def get_json(api, path, *args, **kwargs):
            if "/services/" in path:
                raise kclient.KubernetesAPIError("Service access denied", http_status=403)
            return original_get(api, path, *args, **kwargs)

        monkeypatch.setattr(kclient, "list_items", list_items)
        monkeypatch.setattr(kclient, "get_json", get_json)
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/statefulsets/default/db").json()
        sources = detail["coverage"]["sources"]
        assert detail["coverage"]["partial"]
        assert sources["storage_classes"]["state"] == sources["service"]["state"] == "unavailable"
        assert sources["claims"]["state"] == "complete"
        assert detail["stateful"]["service"]["state"] == "unavailable"
        assert {t["class_state"] for t in detail["stateful"]["templates"]} == {"unknown"}

    def test_daemonset_detail_reports_observed_rollout(self, client, store, cluster_id):
        store.put(
            {
                "apiVersion": "apps/v1",
                "kind": "DaemonSet",
                "metadata": {"name": "agent", "namespace": "default"},
                "spec": {
                    "selector": {"matchLabels": {"app": "agent"}},
                    "template": {"metadata": {"labels": {"app": "agent"}}},
                },
                "status": {"observedGeneration": 1, "desiredNumberScheduled": 0},
            }
        )
        detail = client.get(f"{API}/clusters/{cluster_id}/resources/daemonsets/default/agent").json()
        assert detail["rollout"]["state"] == "waiting" and "stateful" not in detail
        assert detail["capabilities"]["scale"] is False
