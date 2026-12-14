"""Phase 2 Step 3: review authority, safe errors and API-server preconditions."""

from __future__ import annotations

import base64
import copy
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
import yaml

from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.kubernetes import client as kc
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.organizations.models import Organization, OrganizationMembership, User
from tests.fake_kube import kubeconfig_text
from tests.test_identity import ISSUER, identity  # noqa: F401
from tests.test_workloads import DEPLOYMENT, apply, cluster_id, mutation, store  # noqa: F401

API = "/api/v1"
MARKER = "synthetic-sensitive-review-content-3821"


def config(name="review-config", value=MARKER):
    return {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": name}, "data": {"key": value}}


def body(obj=None, **kwargs):
    return {"manifest": json.dumps(obj or config()), "namespace": "default", "dry_run": True, **kwargs}


def reviewed(client, cid, data=None, headers=None):
    data = data or body()
    response = client.post(f"{API}/clusters/{cid}/apply", json=data, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["dry_run"] and response.json()["ok"]
    return {**data, "dry_run": False, "review_id": response.json()["review_id"], "confirm": "APPLY"}, response


def execute(client, cid, data, headers=None):
    return client.post(f"{API}/clusters/{cid}/apply", json=data, headers=headers)


def test_apply_requires_authoritative_review_and_typed_confirmation(client, store, cluster_id):
    assert execute(client, cluster_id, body(dry_run=False)).status_code == 428
    data, planned = reviewed(client, cluster_id)
    assert MARKER not in planned.text and not any(path.endswith("/review-config") for path in store.objects)
    assert execute(client, cluster_id, {**data, "confirm": ""}).status_code == 428
    result = execute(client, cluster_id, data)
    assert result.status_code == 200 and result.json()["results"][0]["applied"]
    assert execute(client, cluster_id, data).status_code == 409
    with get_session_factory()() as db:
        row = db.get(CustomResourceReview, uuid.UUID(data["review_id"]))
        assert row.ciphertext == b"" and row.result["state"] == "finished"
        assert MARKER not in json.dumps(row.result)
    assert MARKER not in client.get(API + "/audit-events").text


@pytest.mark.parametrize(
    "change", ["text", "namespace", "force", "expected", "cluster", "expiry", "connection", "category"]
)
def test_apply_review_is_bound_and_expires(client, store, cluster_id, change):
    data, _ = reviewed(client, cluster_id)
    destination = cluster_id
    if change == "text":
        data["manifest"] += "\n"
    elif change == "namespace":
        data["namespace"] = "other"
    elif change == "force":
        data["force_conflicts"] = True
    elif change == "expected":
        data["expected_target"] = {"uid": "different", "resource_version": "9"}
    elif change == "cluster":
        result = client.post(API + "/clusters/import", json={"name": "other", "kubeconfig": kubeconfig_text()})
        destination = result.json()["cluster_id"]
    else:
        with get_session_factory()() as db:
            row = db.get(CustomResourceReview, uuid.UUID(data["review_id"]))
            if change == "expiry":
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            elif change == "category":
                row.specification = {"category": "custom_workflow"}
            else:
                cluster = db.get(Cluster, uuid.UUID(cluster_id))
                cluster.api_server_override = "https://different.invalid:6443"
            db.commit()
    assert execute(client, destination, data).status_code in {404, 409}
    assert not any(path.endswith("/review-config") for path in store.objects)
    if change == "expiry":
        with get_session_factory()() as db:
            assert db.get(CustomResourceReview, uuid.UUID(data["review_id"])).ciphertext == b""


def test_sensitive_payload_is_encrypted_and_errors_withhold_values(client, store, cluster_id, monkeypatch):
    data, response = reviewed(
        client,
        cluster_id,
        body(
            {
                "apiVersion": "v1",
                "kind": "Secret",
                "metadata": {"name": "review-secret"},
                "stringData": {"token": MARKER},
            }
        ),
    )
    with get_session_factory()() as db:
        row = db.get(CustomResourceReview, uuid.UUID(data["review_id"]))
        assert MARKER.encode() not in row.ciphertext
        assert MARKER not in json.dumps(row.specification)
    assert MARKER not in response.text
    original = store.request

    def denied(method, path, **kwargs):
        if method == "POST":
            return 422, json.dumps(
                {"message": MARKER, "details": {"causes": [{"field": "spec.template", "message": MARKER}]}}
            ).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", denied)
    result = client.post(f"{API}/clusters/{cluster_id}/apply", json=body())
    assert result.status_code == 422 and MARKER not in result.text
    assert result.json()["error"]["details"]["fields"] == ["spec.template"]


@pytest.mark.parametrize(
    "bad",
    [
        "not: [" + MARKER,
        "&cycle {apiVersion: v1, kind: ConfigMap, metadata: {name: c}, data: *cycle}",
        "---\n" * 51,
        json.dumps({**config(), "status": {"unsafe": MARKER}}),
        json.dumps({**config(), "metadata": {"name": "../bad"}}),
        json.dumps({**config(), "metadata": {"name": "bad", "namespace": "../private"}}),
        json.dumps({**config(), "kind": "ServiceAccount"}),
        json.dumps({**config(), "kind": "CustomResourceDefinition", "apiVersion": "apiextensions.k8s.io/v1"}),
        json.dumps({**config(), "kind": "Widget", "apiVersion": "demo.example/v1"}),
    ],
)
def test_manifest_limits_and_policy_are_fail_closed(client, store, cluster_id, bad):
    response = client.post(f"{API}/clusters/{cluster_id}/apply", json={"manifest": bad})
    assert response.status_code in {403, 422}
    assert MARKER not in response.text
    assert not any(method in {"POST", "PATCH", "PUT", "DELETE"} for method, _, _ in store.requests)


def test_byte_limit_and_duplicate_objects_are_rejected(client, store, cluster_id):
    oversized = json.dumps(config(value="é" * 1_100_000), ensure_ascii=False)
    assert len(oversized) < 2_000_000
    assert client.post(f"{API}/clusters/{cluster_id}/apply", json={"manifest": oversized}).status_code == 422
    duplicate = json.dumps({"kind": "List", "items": [config(), config()]})
    assert client.post(f"{API}/clusters/{cluster_id}/apply", json={"manifest": duplicate}).status_code == 422


@pytest.mark.parametrize("replace", [False, True])
def test_live_identity_or_version_change_invalidates_review(client, store, cluster_id, replace):
    saved = store.put(config())
    data, _ = reviewed(client, cluster_id, body(config(value="new-value")))
    changed = copy.deepcopy(saved)
    changed["data"]["key"] = "concurrent-update"
    changed["metadata"].pop("resourceVersion")
    if replace:
        changed["metadata"].pop("uid")
    store.put(changed)
    response = execute(client, cluster_id, data)
    assert response.status_code == 409
    assert store.objects[store.path_for(saved)]["data"]["key"] == "concurrent-update"


def test_create_race_never_adopts_another_object(client, store, cluster_id, monkeypatch):
    data, _ = reviewed(client, cluster_id)
    original = store.request

    def racing(method, path, **kwargs):
        if method == "POST" and not (kwargs.get("params") or {}).get("dryRun"):
            store.put(config(value="other-owner"))
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", racing)
    result = execute(client, cluster_id, data)
    assert result.status_code == 200 and not result.json()["ok"]
    assert not result.json()["results"][0]["applied"]
    assert store.objects["/api/v1/namespaces/default/configmaps/review-config"]["data"]["key"] == "other-owner"


def test_update_race_is_rejected_by_api_server_precondition(client, store, cluster_id, monkeypatch):
    store.put(config())
    data, _ = reviewed(client, cluster_id, body(config(value="desired")))
    original = store.request

    def racing(method, path, **kwargs):
        if method == "PATCH" and not (kwargs.get("params") or {}).get("dryRun"):
            current = copy.deepcopy(store.objects[path])
            current["data"]["key"] = "other-update"
            current["metadata"].pop("resourceVersion")
            store.put(current)
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", racing)
    result = execute(client, cluster_id, data)
    assert not result.json()["ok"] and result.json()["results"][0]["applied"] is False
    assert store.objects["/api/v1/namespaces/default/configmaps/review-config"]["data"]["key"] == "other-update"


def test_force_requires_separate_consent_and_is_audited(client, store, cluster_id, monkeypatch):
    store.put(config())
    original = store.request

    def conflict(method, path, **kwargs):
        if method == "PATCH" and (kwargs.get("params") or {}).get("force") != "true":
            return 409, json.dumps({"message": MARKER}).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", conflict)
    response = client.post(f"{API}/clusters/{cluster_id}/apply", json=body(config(value="desired")))
    assert response.status_code == 409 and MARKER not in response.text
    assert client.post(f"{API}/clusters/{cluster_id}/apply", json=body(force_conflicts=True)).status_code == 428
    data, _ = reviewed(
        client, cluster_id, body(config(value="desired"), force_conflicts=True, force_confirmation="TAKE OWNERSHIP")
    )
    assert execute(client, cluster_id, data).json()["ok"]
    events = client.get(API + "/audit-events", params={"action": "kubernetes.apply"}).json()["items"]
    assert events[0]["details"]["force_conflicts"] is True


def test_partial_failure_and_unknown_outcome_are_honest_and_non_replayable(client, store, cluster_id, monkeypatch):
    batch = {"kind": "List", "items": [config(name) for name in ("one", "two", "three")]}
    data, _ = reviewed(client, cluster_id, body(batch))
    original = store.request

    def failing(method, path, **kwargs):
        obj = json.loads(kwargs["body"]) if kwargs.get("body") else {}
        if (
            method == "POST"
            and not (kwargs.get("params") or {}).get("dryRun")
            and obj.get("metadata", {}).get("name") == "two"
        ):
            raise kc.ClusterUnreachableError(MARKER)
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", failing)
    result = execute(client, cluster_id, data)
    assert result.status_code == 200 and not result.json()["ok"] and MARKER not in result.text
    rows = result.json()["results"]
    assert [row["action"] for row in rows] == ["create", "error", "skipped"]
    assert [row["applied"] for row in rows] == [True, None, False]
    assert execute(client, cluster_id, data).status_code == 409
    assert "/api/v1/namespaces/default/configmaps/one" in store.objects
    assert "/api/v1/namespaces/default/configmaps/three" not in store.objects


def test_concurrent_execution_can_claim_review_only_once(client, store, cluster_id, monkeypatch):
    data, _ = reviewed(client, cluster_id)
    entered, release = threading.Event(), threading.Event()
    original = store.request

    def held(method, path, **kwargs):
        if method == "POST" and not (kwargs.get("params") or {}).get("dryRun"):
            entered.set()
            assert release.wait(10)
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", held)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(execute, client, cluster_id, data)
        try:
            assert entered.wait(10)
            assert execute(client, cluster_id, data).status_code == 409
        finally:
            release.set()
        assert first.result(timeout=15).json()["ok"]


def test_direct_actions_require_expected_identity_and_delete_has_write_preconditions(
    client, store, cluster_id, monkeypatch
):
    apply(client, cluster_id, json.dumps(DEPLOYMENT))
    base = f"{API}/clusters/{cluster_id}/resources/deployments/default/web"
    assert client.post(base + "/scale", json={"replicas": 3}).status_code == 428
    obj = client.get(base).json()["object"]
    expected = {"uid": obj["metadata"]["uid"], "resource_version": obj["metadata"]["resourceVersion"]}
    assert client.post(base + "/restart", json={"expected_target": {**expected, "uid": "replaced"}}).status_code == 409
    original = store.request

    def racing(method, path, **kwargs):
        if method == "DELETE":
            replacement = copy.deepcopy(store.objects[path])
            replacement["metadata"].pop("uid")
            replacement["metadata"].pop("resourceVersion")
            store.put(replacement)
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", racing)
    result = client.delete(
        base,
        params={
            "confirm": "web",
            "expected_uid": expected["uid"],
            "expected_resource_version": expected["resource_version"],
        },
    )
    assert result.status_code == 409
    assert store.objects["/apis/apps/v1/namespaces/default/deployments/web"]["metadata"]["uid"] != expected["uid"]


def test_review_isolated_by_real_actor_context_and_permissions(identity, store):
    headers = {
        **identity.bearer(),
        "X-Organization-ID": str(identity.organization_id),
        "X-Project-ID": str(identity.project_id),
    }
    response = identity.client.post(
        API + "/clusters/import", headers=headers, json={"name": "scoped-review", "kubeconfig": kubeconfig_text()}
    )
    cid = response.json()["cluster_id"]
    data, _ = reviewed(identity.client, cid, headers=headers)
    with get_session_factory()() as db:
        bob = User(subject=ISSUER + "|bob", display_name="Bob")
        foreign = Organization(name="Foreign reviews", slug="foreign-reviews")
        db.add_all([bob, foreign])
        db.flush()
        db.add_all(
            [
                OrganizationMembership(user_id=bob.id, organization_id=identity.organization_id, role="operator"),
                OrganizationMembership(user_id=identity.user_id, organization_id=foreign.id, role="operator"),
            ]
        )
        db.commit()
        foreign_id = foreign.id
    assert execute(identity.client, cid, data, {**headers, **identity.bearer(sub="bob")}).status_code == 404
    assert (
        execute(identity.client, cid, data, {k: v for k, v in headers.items() if k != "X-Project-ID"}).status_code
        == 404
    )
    assert (
        execute(
            identity.client,
            cid,
            data,
            {**{k: v for k, v in headers.items() if k != "X-Project-ID"}, "X-Organization-ID": str(foreign_id)},
        ).status_code
        == 404
    )
    identity.role("viewer")
    assert execute(identity.client, cid, data, headers).status_code == 403
    assert identity.client.post(f"{API}/clusters/{cid}/apply", headers=headers, json=body()).status_code == 403


def test_editor_snapshot_and_unknown_fields_ownership_and_status_are_preserved(client, store, cluster_id):
    obj = copy.deepcopy(DEPLOYMENT)
    obj["metadata"].update(
        finalizers=["example.test/protect"],
        ownerReferences=[{"apiVersion": "batch/v1", "kind": "Job", "name": "owner", "uid": "owner-uid"}],
    )
    obj["status"] = {"observedGeneration": 1, "availableReplicas": 2}
    obj["spec"]["progressDeadlineSeconds"] = 600
    saved = store.put(obj)
    desired = copy.deepcopy(DEPLOYMENT)
    desired["spec"]["replicas"] = 3
    expected = {"uid": saved["metadata"]["uid"], "resource_version": saved["metadata"]["resourceVersion"]}
    data, _ = reviewed(client, cluster_id, body(desired, expected_target=expected))
    result = execute(client, cluster_id, data)
    assert result.json()["ok"]
    actual = store.objects[store.path_for(saved)]
    assert actual["metadata"]["finalizers"] == saved["metadata"]["finalizers"]
    assert actual["metadata"]["ownerReferences"] == saved["metadata"]["ownerReferences"]
    assert actual["status"] == saved["status"] and actual["spec"]["progressDeadlineSeconds"] == 600
    response = client.post(f"{API}/clusters/{cluster_id}/apply", json=body(desired, expected_target=expected))
    assert response.status_code == 409


def test_admission_drift_requires_new_review_before_any_write(client, store, cluster_id, monkeypatch):
    data, _ = reviewed(client, cluster_id)
    original = store.request

    def different(method, path, **kwargs):
        status, raw = original(method, path, **kwargs)
        if method == "POST" and (kwargs.get("params") or {}).get("dryRun"):
            value = json.loads(raw)
            value.setdefault("metadata", {}).setdefault("annotations", {})["example.test/admission"] = "changed"
            return status, json.dumps(value).encode()
        return status, raw

    monkeypatch.setattr(store, "request", different)
    assert execute(client, cluster_id, data).status_code == 409
    assert not any(path.endswith("/review-config") for path in store.objects)


def admitted_token_volume(value: dict) -> dict:
    """What the ServiceAccount admission plugin adds to a Pod: a fresh random suffix every time."""
    volume = f"kube-api-access-{uuid.uuid4().hex[:5]}"
    spec = value.setdefault("spec", {})
    spec.setdefault("volumes", []).append(
        {"name": volume, "projected": {"sources": [{"serviceAccountToken": {"path": "token"}}]}}
    )
    for container in spec.get("containers", []):
        container.setdefault("volumeMounts", []).append(
            {"name": volume, "mountPath": "/var/run/secrets/kubernetes.io/serviceaccount", "readOnly": True}
        )
    return value


def test_reviewed_pod_with_admission_generated_token_volume_can_be_applied(client, store, cluster_id, monkeypatch):
    """Step 13 live finding: each dry run of a Pod names its token volume afresh, which is not drift."""
    original = store.request

    def admitted(method, path, **kwargs):
        status, raw = original(method, path, **kwargs)
        if method in ("POST", "PATCH") and "/pods" in path and status < 300:
            return status, json.dumps(admitted_token_volume(json.loads(raw))).encode()
        return status, raw

    monkeypatch.setattr(store, "request", admitted)
    pod = {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": "client"},
        "spec": {"containers": [{"name": "app", "image": "busybox:1.37.0"}]},
    }
    data, _ = reviewed(client, cluster_id, body(pod))
    response = execute(client, cluster_id, data)
    assert response.status_code == 200, response.text
    assert [r["action"] for r in response.json()["results"]] == ["create"]
    assert "/api/v1/namespaces/default/pods/client" in store.objects


def admitted_job(value: dict) -> dict:
    """What a create dry run of a Job returns: a new UID, copied into its selector and template labels."""
    uid = str(uuid.uuid4())
    value.setdefault("metadata", {})["uid"] = uid
    generated = {"batch.kubernetes.io/controller-uid": uid, "controller-uid": uid}
    spec = value.setdefault("spec", {})
    spec["selector"] = {"matchLabels": {"batch.kubernetes.io/controller-uid": uid}}
    spec.setdefault("template", {}).setdefault("metadata", {}).setdefault("labels", {}).update(generated)
    return value


def test_reviewed_job_whose_dry_run_generates_its_uid_can_be_applied(client, store, cluster_id, monkeypatch):
    """Step 13 live finding: each create dry run of a Job carries a new UID in its labels."""
    original = store.request

    def admitted(method, path, **kwargs):
        status, raw = original(method, path, **kwargs)
        dry = (kwargs.get("params") or {}).get("dryRun")
        if dry and method in ("POST", "PATCH") and "/jobs" in path and status < 300:
            return status, json.dumps(admitted_job(json.loads(raw))).encode()
        return status, raw

    monkeypatch.setattr(store, "request", admitted)
    template = {"spec": {"restartPolicy": "Never", "containers": [{"name": "run", "image": "busybox:1.37.0"}]}}
    job = {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "once"}, "spec": {"template": template}}
    data, _ = reviewed(client, cluster_id, body(job))
    response = execute(client, cluster_id, data)
    assert response.status_code == 200, response.text
    assert [r["action"] for r in response.json()["results"]] == ["create"]


def test_drift_comparison_ignores_only_the_generated_token_volume_name():
    from app.modules.kubernetes.apply import drift_comparable

    def pod(**spec):
        meta, containers = {"name": "p"}, [{"name": "a"}]
        return {"apiVersion": "v1", "kind": "Pod", "metadata": meta, "spec": {"containers": containers, **spec}}

    first, second = admitted_token_volume(pod()), admitted_token_volume(pod())
    assert first != second and drift_comparable(first) == drift_comparable(second)
    # Any other difference is still drift: a changed token path, or a non-token volume with a look-alike name.
    changed = copy.deepcopy(second)
    changed["spec"]["volumes"][0]["projected"]["sources"][0]["serviceAccountToken"]["path"] = "other"
    assert drift_comparable(first) != drift_comparable(changed)
    look_alike = pod(volumes=[{"name": "kube-api-access-abcde", "emptyDir": {}}])
    other = pod(volumes=[{"name": "kube-api-access-vwxyz", "emptyDir": {}}])
    assert drift_comparable(look_alike) != drift_comparable(other)
    # Other kinds are compared exactly as before.
    config_map = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "kube-api-access-abcde"}}
    renamed = {**config_map, "metadata": {"name": "kube-api-access-vwxyz"}}
    assert drift_comparable(config_map) != drift_comparable(renamed)


def test_drift_comparison_ignores_only_the_objects_own_generated_uid():
    from app.modules.kubernetes.apply import drift_comparable

    def job():
        return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "j"}, "spec": {"template": {"spec": {}}}}

    first, second = admitted_job(job()), admitted_job(job())
    assert drift_comparable(first) == drift_comparable(second)
    # A label that differs in anything but the object's own UID is still drift.
    changed = copy.deepcopy(second)
    changed["spec"]["template"]["metadata"]["labels"]["controller-uid"] = str(uuid.uuid4())
    assert drift_comparable(first) != drift_comparable(changed)


def test_policy_update_preserves_fields_and_cannot_delete_foreign_policy(client, store, cluster_id):
    apply(client, cluster_id, json.dumps(DEPLOYMENT))
    url = f"{API}/clusters/{cluster_id}/deployments/default/web/scaling-policy"
    parameters = {"minimum": 1, "maximum": 4, "metric": "cpu", "target_utilization": 70}
    assert mutation(client, "PUT", url, json=parameters).status_code == 200
    path = next(path for path in store.objects if "/horizontalpodautoscalers/" in path)
    policy = store.objects[path]
    policy["metadata"].setdefault("annotations", {})["example.test/retained"] = "retained"
    policy["status"] = {"currentReplicas": 2}
    policy["spec"]["scaleTargetRef"]["apiVersion"] = "apps/v1"
    response = mutation(client, "PUT", url, json={**parameters, "maximum": 5})
    assert response.status_code == 200, response.text
    updated = store.objects[path]
    assert updated["metadata"]["annotations"]["example.test/retained"] == "retained"
    assert updated["status"]["currentReplicas"] == 2
    updated["metadata"]["labels"]["app.kubernetes.io/managed-by"] = "other-controller"
    assert mutation(client, "PUT", url, json=parameters).status_code == 409
    # A foreign autoscaler is listed, but it is not the platform's scaling policy: there is
    # no policy identity to delete with, and the server refuses before any write.
    detail = client.get(f"{API}/clusters/{cluster_id}/resources/deployments/default/web").json()
    assert detail["scaling_policy"] is None
    assert [(a["name"], a["managed_by_platform"]) for a in detail["autoscalers"]] == [
        (updated["metadata"]["name"], False)
    ]
    assert mutation(client, "DELETE", url).status_code == 428
    assert path in store.objects


def test_request_budget_stops_new_writes_without_claiming_an_unknown_outcome(client, store, cluster_id, monkeypatch):
    from app.modules.workloads import reviews

    now = [0.0]
    monkeypatch.setattr(reviews, "clock", lambda: now[0])
    data, _ = reviewed(client, cluster_id)
    original = store.request

    def consume_budget(method, path, **kwargs):
        status, raw = original(method, path, **kwargs)
        if method == "POST" and (kwargs.get("params") or {}).get("dryRun"):
            now[0] = 31.0
        return status, raw

    monkeypatch.setattr(store, "request", consume_budget)
    result = execute(client, cluster_id, data)
    assert result.status_code == 200 and not result.json()["ok"]
    assert result.json()["results"][0]["applied"] is False
    assert "budget exhausted" in result.json()["results"][0]["error"]
    assert not any(method == "POST" and not params.get("dryRun") for method, _, params in store.requests)


def test_budget_bounds_each_call_and_does_not_dispatch_after_deadline(monkeypatch):
    from app.modules.workloads import reviews

    class RecordingAPI:
        def __init__(self):
            self.calls = []

        def request(self, method, path, **kwargs):
            self.calls.append(kwargs)
            return 200, b"{}"

        def close(self):
            pass

    ticks = iter([0.0, 29.0, 31.0])
    monkeypatch.setattr(reviews, "clock", lambda: next(ticks))
    underlying = RecordingAPI()
    api = reviews.BudgetAPI(underlying)
    api.request("GET", "/api/v1")
    assert underlying.calls[0]["timeout"] == 1.0
    with pytest.raises(reviews.ReviewDeadlineExceeded):
        api.request("POST", "/api/v1/namespaces")
    assert len(underlying.calls) == 1


def test_registered_gateway_capability_keeps_the_shared_review_path(client, store, cluster_id):
    gateway = {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "Gateway",
        "metadata": {"name": "review-gateway"},
        "spec": {"gatewayClassName": "example", "listeners": [{"name": "http", "protocol": "HTTP", "port": 80}]},
    }
    data, response = reviewed(client, cluster_id, body(gateway))
    assert response.json()["results"][0]["kind"] == "Gateway"
    result = execute(client, cluster_id, data)
    assert result.json()["ok"] and result.json()["results"][0]["applied"]


def test_review_expiring_during_validation_cannot_dispatch_a_write(client, store, cluster_id, monkeypatch):
    from app.modules.workloads import reviews

    data, _ = reviewed(client, cluster_id)
    instant = [datetime.now(UTC)]
    monkeypatch.setattr(reviews, "utcnow", lambda: instant[0])
    original = store.request

    def expiry(method, path, **kwargs):
        result = original(method, path, **kwargs)
        if method == "POST" and (kwargs.get("params") or {}).get("dryRun"):
            instant[0] += timedelta(minutes=6)
        return result

    monkeypatch.setattr(store, "request", expiry)
    result = execute(client, cluster_id, data)
    assert result.status_code == 409 and "expired" in result.json()["error"]["message"]
    assert not any(method == "POST" and not params.get("dryRun") for method, _, params in store.requests)


def test_immutable_errors_report_safe_field_paths_not_rejected_values(client, store, cluster_id, monkeypatch):
    original = store.request

    def immutable(method, path, **kwargs):
        if method == "POST":
            return 422, json.dumps(
                {
                    "message": MARKER,
                    "details": {
                        "causes": [
                            {
                                "field": "spec.selector",
                                "reason": "FieldValueInvalid",
                                "message": MARKER + ": field is immutable",
                            }
                        ]
                    },
                }
            ).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(store, "request", immutable)
    response = client.post(f"{API}/clusters/{cluster_id}/apply", json=body())
    assert response.status_code == 422 and "immutable-field" in response.json()["error"]["message"]
    assert response.json()["error"]["details"]["fields"] == ["spec.selector"]
    assert MARKER not in response.text


def test_admission_cannot_silently_rename_the_reviewed_target(client, store, cluster_id, monkeypatch):
    original = store.request

    def renamed(method, path, **kwargs):
        status, raw = original(method, path, **kwargs)
        if method == "POST" and (kwargs.get("params") or {}).get("dryRun"):
            value = json.loads(raw)
            value["metadata"]["name"] = "unexpected-target"
            return status, json.dumps(value).encode()
        return status, raw

    monkeypatch.setattr(store, "request", renamed)
    result = client.post(f"{API}/clusters/{cluster_id}/apply", json=body())
    assert result.status_code == 422 and "identity" in result.json()["error"]["message"]
    assert not any(method == "POST" and not params.get("dryRun") for method, _, params in store.requests)


def _guided(kind: str) -> dict:
    """Shape produced by the shared Step 4 Pod/Deployment/ReplicaSet form."""
    containers = [
        {
            "name": "web",
            "image": "nginx:1.27",
            "ports": [{"name": "http", "containerPort": 80}],
            "env": [
                {"name": "MODE", "valueFrom": {"configMapKeyRef": {"name": "web", "key": "mode", "optional": True}}}
            ],
            "envFrom": [{"secretRef": {"name": "web-env"}}],
            "readinessProbe": {"httpGet": {"path": "/", "port": "http"}, "periodSeconds": 10},
            "volumeMounts": [{"name": "data", "mountPath": "/data"}],
        },
        {"name": "sidecar", "image": "busybox:1.36", "command": ["sleep", "3600"]},
    ]
    pod_spec = {"containers": containers, "volumes": [{"name": "data", "emptyDir": {}}]}
    labels = {"app": "guided"}
    if kind == "Pod":
        return {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {"name": "guided", "labels": labels},
            "spec": {**pod_spec, "restartPolicy": "Never"},
        }
    spec: dict = {
        "replicas": 1,
        "selector": {"matchLabels": labels},
        "template": {"metadata": {"labels": labels}, "spec": pod_spec},
    }
    if kind == "DaemonSet":
        del spec["replicas"]  # one Pod per eligible node
        spec["updateStrategy"] = {"rollingUpdate": {"maxUnavailable": 1}}
    if kind == "StatefulSet":
        spec["serviceName"] = "guided"
        spec["updateStrategy"] = {"rollingUpdate": {"partition": 0}}
        spec["volumeClaimTemplates"] = [
            {
                "metadata": {"name": "state"},
                "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}},
            }
        ]
        containers[0]["volumeMounts"].append({"name": "state", "mountPath": "/state"})
    if kind in ("Job", "CronJob"):
        job = {
            "backoffLimit": 2,
            "ttlSecondsAfterFinished": 600,
            "template": {"metadata": {"labels": labels}, "spec": {**pod_spec, "restartPolicy": "Never"}},
        }
        if kind == "Job":
            return {"apiVersion": "batch/v1", "kind": "Job", "metadata": {"name": "guided"}, "spec": job}
        return {
            "apiVersion": "batch/v1",
            "kind": "CronJob",
            "metadata": {"name": "guided"},
            "spec": {"schedule": "0 3 * * *", "concurrencyPolicy": "Forbid", "jobTemplate": {"spec": job}},
        }
    return {"apiVersion": "apps/v1", "kind": kind, "metadata": {"name": "guided"}, "spec": spec}


@pytest.mark.parametrize("kind", ["Pod", "ReplicaSet", "Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob"])
def test_guided_form_kinds_create_through_the_shared_review(client, store, cluster_id, kind):
    obj = _guided(kind)
    data, planned = reviewed(client, cluster_id, body(obj))
    assert planned.json()["results"][0]["action"] == "create"
    assert not any(path.endswith("/guided") for path in store.objects)
    result = execute(client, cluster_id, data)
    assert result.status_code == 200 and result.json()["results"][0]["applied"]
    saved = store.objects[store.path_for(obj)]
    spec = (
        saved["spec"]
        if kind == "Pod"
        else saved["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        if kind == "CronJob"
        else saved["spec"]["template"]["spec"]
    )
    assert [c["name"] for c in spec["containers"]] == ["web", "sidecar"]
    assert spec["containers"][0]["env"][0]["valueFrom"]["configMapKeyRef"] == {
        "name": "web",
        "key": "mode",
        "optional": True,
    }


def test_guided_service_creates_and_edits_through_the_shared_review(client, store, cluster_id):
    """Shape produced by the shared Step 7 Service builder (standalone or Deployment-attached)."""
    obj = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "guided", "labels": {"app": "guided"}},
        "spec": {
            "type": "NodePort",
            "selector": {"app": "guided"},
            "ports": [
                {"name": "http", "port": 80, "targetPort": "http"},
                {"name": "dns", "port": 53, "protocol": "UDP"},
            ],
        },
    }
    data, planned = reviewed(client, cluster_id, body(obj))
    assert planned.json()["results"][0]["action"] == "create"
    assert execute(client, cluster_id, data).json()["ok"]
    path = store.path_for({**obj, "metadata": {**obj["metadata"], "namespace": "default"}})
    saved = store.objects[path]
    # Simulate the allocations the API server makes, then edit from the cleaned live object.
    saved["spec"].update(clusterIP="10.0.0.7", clusterIPs=["10.0.0.7"], ipFamilies=["IPv4"])
    saved["spec"]["ports"][0]["nodePort"] = 30080
    desired = copy.deepcopy(saved)
    for key in ("uid", "resourceVersion", "creationTimestamp", "generation"):
        desired["metadata"].pop(key, None)
    desired["spec"]["type"] = "ClusterIP"
    for port in desired["spec"]["ports"]:
        port.pop("nodePort", None)
    expected = {"uid": saved["metadata"]["uid"], "resource_version": saved["metadata"]["resourceVersion"]}
    data, planned = reviewed(client, cluster_id, body(desired, expected_target=expected))
    assert planned.json()["results"][0]["action"] == "update"
    assert execute(client, cluster_id, data).json()["ok"]
    actual = store.objects[path]
    assert actual["spec"]["clusterIP"] == "10.0.0.7" and actual["spec"]["ipFamilies"] == ["IPv4"]
    assert actual["spec"]["type"] == "ClusterIP" and all("nodePort" not in p for p in actual["spec"]["ports"])


def test_owned_replicaset_edit_keeps_owner_and_needs_current_identity(client, store, cluster_id):
    obj = _guided("ReplicaSet")
    obj["metadata"]["ownerReferences"] = [
        {"apiVersion": "apps/v1", "kind": "Deployment", "name": "guided", "uid": "dep-uid", "controller": True}
    ]
    saved = store.put(obj)
    desired = copy.deepcopy(obj)
    del desired["metadata"]["ownerReferences"]  # omitted, not an explicit removal
    desired["spec"]["template"]["spec"]["containers"][1]["image"] = "busybox:1.37"
    expected = {"uid": saved["metadata"]["uid"], "resource_version": saved["metadata"]["resourceVersion"]}
    data, _ = reviewed(client, cluster_id, body(desired, expected_target=expected))
    assert execute(client, cluster_id, data).json()["ok"]
    actual = store.objects[store.path_for(saved)]
    assert actual["metadata"]["ownerReferences"] == obj["metadata"]["ownerReferences"]
    assert actual["spec"]["template"]["spec"]["containers"][1]["image"] == "busybox:1.37"
    stale = client.post(f"{API}/clusters/{cluster_id}/apply", json=body(desired, expected_target=expected))
    assert stale.status_code == 409


def test_guided_statefulset_creates_its_headless_service_first(client, store, cluster_id):
    service = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": "guided"},
        "spec": {"clusterIP": "None", "selector": {"app": "guided"}},
    }
    sts = _guided("StatefulSet")
    manifest = yaml.safe_dump_all([service, sts], sort_keys=False)
    data, planned = reviewed(client, cluster_id, {**body(), "manifest": manifest})
    assert [r["kind"] for r in planned.json()["results"]] == ["Service", "StatefulSet"]
    assert [r["action"] for r in planned.json()["results"]] == ["create", "create"]
    result = execute(client, cluster_id, data).json()
    assert result["ok"] and all(r["applied"] for r in result["results"])
    saved = store.objects[store.path_for(sts)]
    assert saved["spec"]["serviceName"] == "guided"
    assert saved["spec"]["volumeClaimTemplates"][0]["metadata"]["name"] == "state"
    assert store.objects[store.path_for(service)]["spec"]["clusterIP"] == "None"


# ----------------------------------------------------------------------------- Step 8: Secret per-key choices

OLD_A, OLD_B, OLD_C = (base64.b64encode(f"{MARKER}-{key}".encode()).decode() for key in "abc")
NEW_B = base64.b64encode(f"{MARKER}-replacement".encode()).decode()


def _live_secret(client, store, cluster_id):
    obj = {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "Opaque",
        "metadata": {"name": "guided-secret", "labels": {"app": "web"}},
        "data": {"a": OLD_A, "b": OLD_B, "c": OLD_C},
    }
    data, _ = reviewed(client, cluster_id, body(obj))
    assert execute(client, cluster_id, data).json()["ok"]
    path = store.path_for({**obj, "metadata": {**obj["metadata"], "namespace": "default"}})
    saved = store.objects[path]
    expected = {"uid": saved["metadata"]["uid"], "resource_version": saved["metadata"]["resourceVersion"]}
    return path, expected


def _form_secret(**data):
    """What the Secret form sends: only replaced/new values; kept keys are named, never echoed."""
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": "Opaque",
        "metadata": {"name": "guided-secret", "namespace": "default", "labels": {"app": "web", "tier": "api"}},
        **({"data": data} if data else {}),
    }


REPLACE = {"edit_mode": "replace"}


def test_secret_form_keeps_replaces_and_deletes_keys_with_a_guarded_replace(client, store, cluster_id, monkeypatch):
    path, expected = _live_secret(client, store, cluster_id)
    choices = {"keep": ["a"], "remove": ["c"]}
    data, planned = reviewed(
        client, cluster_id, body(_form_secret(b=NEW_B), expected_target=expected, secret_keys=choices, **REPLACE)
    )
    result = planned.json()["results"][0]
    assert result["action"] == "update" and "remove /data/c" in result["diff"] and "/data/a" not in result["diff"]
    for value in (OLD_A, OLD_B, OLD_C, NEW_B, MARKER):
        assert value not in planned.text
    with get_session_factory()() as db:
        row = db.get(CustomResourceReview, uuid.UUID(data["review_id"]))
        assert OLD_A.encode() not in row.ciphertext and MARKER.encode() not in row.ciphertext
    # The choices and the edit mode are part of the reviewed intent.
    assert execute(client, cluster_id, {**data, "secret_keys": {"keep": ["a"], "remove": []}}).status_code == 409
    data, _ = reviewed(
        client, cluster_id, body(_form_secret(b=NEW_B), expected_target=expected, secret_keys=choices, **REPLACE)
    )
    assert execute(client, cluster_id, {**data, "edit_mode": "apply", "secret_keys": None}).status_code in {409, 422}
    data, _ = reviewed(
        client, cluster_id, body(_form_secret(b=NEW_B), expected_target=expected, secret_keys=choices, **REPLACE)
    )
    writes = []
    original = store.request

    def spy(method, path_, **kwargs):
        if method in {"PUT", "PATCH"} and not (kwargs.get("params") or {}).get("dryRun"):
            writes.append((method, json.loads(kwargs["body"])))
        return original(method, path_, **kwargs)

    monkeypatch.setattr(store, "request", spy)
    assert execute(client, cluster_id, data).json()["ok"]
    # One PUT, pinned to the reviewed version, carrying the kept value the browser never had.
    [(method, sent)] = writes
    assert method == "PUT" and sent["metadata"]["resourceVersion"] == expected["resource_version"]
    saved = store.objects[path]
    assert saved["data"] == {"a": OLD_A, "b": NEW_B} and saved["metadata"]["labels"]["tier"] == "api"
    audit = client.get(API + "/audit-events").text
    assert MARKER not in audit and OLD_A not in audit and NEW_B not in audit


def test_guarded_replace_refuses_a_target_changed_after_review(client, store, cluster_id):
    path, expected = _live_secret(client, store, cluster_id)
    data, _ = reviewed(
        client,
        cluster_id,
        body(_form_secret(b=NEW_B), expected_target=expected, secret_keys={"keep": ["a"], "remove": ["c"]}, **REPLACE),
    )
    store.objects[path]["data"]["d"] = OLD_A  # another writer adds a key after the review
    store.version += 1
    store.objects[path]["metadata"]["resourceVersion"] = str(store.version)
    assert execute(client, cluster_id, data).status_code == 409
    assert store.objects[path]["data"]["c"] == OLD_C and store.objects[path]["data"]["d"] == OLD_A


def test_secret_form_refuses_undecided_overlapping_and_vanished_keys(client, store, cluster_id):
    _, expected = _live_secret(client, store, cluster_id)

    def review(manifest, choices, target=expected, **extra):
        return client.post(
            f"{API}/clusters/{cluster_id}/apply",
            json=body(manifest, expected_target=target, secret_keys=choices, **{**REPLACE, **extra}),
        )

    undecided = review(_form_secret(b=NEW_B), {"keep": ["a"], "remove": []})
    assert undecided.status_code == 422 and "missing: c" in undecided.text
    assert review(_form_secret(b=NEW_B), {"keep": ["a", "b"], "remove": ["c"]}).status_code == 422
    assert review(_form_secret(b=NEW_B), {"keep": ["a", "c"], "remove": ["c"]}).status_code == 422
    vanished = review(_form_secret(b=NEW_B), {"keep": ["a", "c", "gone"], "remove": []})
    assert vanished.status_code == 409 and "gone" in vanished.text
    # Choices and replace only apply to editing one existing Secret/ConfigMap, without force.
    assert review(_form_secret(), {"keep": ["a", "b", "c"], "remove": []}, target=None).status_code == 422
    assert review(_form_secret(), {"keep": ["a", "b", "c"], "remove": []}, edit_mode="apply").status_code == 422
    assert review(config(), {"keep": [], "remove": []}).status_code == 422
    forced = client.post(
        f"{API}/clusters/{cluster_id}/apply",
        json=body(
            _form_secret(),
            expected_target=expected,
            secret_keys={"keep": ["a", "b", "c"], "remove": []},
            force_conflicts=True,
            force_confirmation="TAKE OWNERSHIP",
            **REPLACE,
        ),
    )
    assert forced.status_code == 422
    deployment = client.post(
        f"{API}/clusters/{cluster_id}/apply", json=body(DEPLOYMENT, expected_target=expected, **REPLACE)
    )
    assert deployment.status_code == 422
    # Redaction markers can never be applied as values, with or without choices.
    marker = review(_form_secret(b="<redacted>"), {"keep": ["a"], "remove": ["c"]})
    assert marker.status_code == 422 and "redacted" in marker.text
    for response in (undecided, vanished, marker):
        assert MARKER not in response.text and OLD_A not in response.text


def test_secret_key_deletion_that_kubernetes_would_keep_is_refused(client, store, cluster_id, monkeypatch):
    """Defence in depth: if a dry run still shows a deleted key, the review says so instead of applying."""
    path, expected = _live_secret(client, store, cluster_id)
    original = store.request

    def lingering(method, path_, **kwargs):
        status, raw = original(method, path_, **kwargs)
        if method == "PUT" and (kwargs.get("params") or {}).get("dryRun") == "All":
            result = json.loads(raw)
            result["data"]["c"] = OLD_C
            raw = json.dumps(result).encode()
        return status, raw

    monkeypatch.setattr(store, "request", lingering)
    response = client.post(
        f"{API}/clusters/{cluster_id}/apply",
        json=body(
            _form_secret(b=NEW_B), expected_target=expected, secret_keys={"keep": ["a"], "remove": ["c"]}, **REPLACE
        ),
    )
    assert response.status_code == 422 and "would keep deleted Secret key(s) c" in response.text
    assert MARKER not in response.text and store.objects[path]["data"]["c"] == OLD_C


def test_replace_denied_by_kubernetes_rbac_is_a_clear_permission_error(client, store, cluster_id, monkeypatch):
    """The client raises on 403 itself; a credential without `update` must not look like an unknown outcome."""
    from app.modules.kubernetes.client import ClusterAuthError

    path, expected = _live_secret(client, store, cluster_id)
    original = store.request

    def forbidden(method, path_, **kwargs):
        if method == "PUT":
            raise ClusterAuthError("denied", details={"path": path_, "http_status": 403, "category": "permission"})
        return original(method, path_, **kwargs)

    monkeypatch.setattr(store, "request", forbidden)
    response = client.post(
        f"{API}/clusters/{cluster_id}/apply",
        json=body(
            _form_secret(b=NEW_B), expected_target=expected, secret_keys={"keep": ["a"], "remove": ["c"]}, **REPLACE
        ),
    )
    assert response.status_code == 403
    assert "Kubernetes denied this action" in response.text and "update" in response.text
    assert "inspect live state" not in response.text and MARKER not in response.text
    assert store.objects[path]["data"]["c"] == OLD_C


def test_configmap_form_edit_uses_a_guarded_replace(client, store, cluster_id):
    obj = config("guided-replace")
    data, _ = reviewed(client, cluster_id, body(obj))
    assert execute(client, cluster_id, data).json()["ok"]
    path = store.path_for({**obj, "metadata": {**obj["metadata"], "namespace": "default"}})
    saved = store.objects[path]
    expected = {"uid": saved["metadata"]["uid"], "resource_version": saved["metadata"]["resourceVersion"]}
    desired = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "guided-replace"}, "data": {"other": "x"}}
    data, planned = reviewed(client, cluster_id, body(desired, expected_target=expected, **REPLACE))
    assert "remove /data/key" in planned.json()["results"][0]["diff"]
    assert execute(client, cluster_id, data).json()["ok"]
    assert store.objects[path]["data"] == {"other": "x"}


def test_configmap_binary_and_immutable_data_go_through_the_shared_review(client, store, cluster_id):
    obj = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "guided-config"},
        "immutable": True,
        "data": {"app.properties": "mode=prod\n"},
        "binaryData": {"logo.png": base64.b64encode(b"\x89PNG\r\n").decode()},
    }
    data, planned = reviewed(client, cluster_id, body(obj))
    assert planned.json()["results"][0]["action"] == "create"
    assert execute(client, cluster_id, data).json()["ok"]
    saved = store.objects[store.path_for({**obj, "metadata": {**obj["metadata"], "namespace": "default"}})]
    assert saved["binaryData"] == obj["binaryData"] and saved["immutable"] is True
