"""Real approvals/executor/storage with simulated, content-guarded Kubernetes writes."""

import copy
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.db.session import get_session_factory
from app.modules.kubernetes import remediation_restart as rr
from app.modules.kubernetes.remediation_models import DeploymentRestartRequest as Request
from tests.test_remediation import environment  # noqa: F401

DP = "/apis/apps/v1/namespaces/default/deployments/app"


@pytest.fixture(autouse=True)
def ready_endpoint(monkeypatch):
    from tests.fake_store import FakeStore

    request = FakeStore.request

    def transport(self, method, path, **kwargs):
        if method == "GET" and path == "/readyz":
            return 200, b"ok"
        if method == "PUT" and path == DP:
            params = kwargs.get("params") or {}
            self.requests.append((method, path, params))
            desired = kwargs["body"]
            desired = json.loads(desired) if isinstance(desired, bytes) else copy.deepcopy(desired)
            live = self.objects[path]
            if desired["metadata"].get("resourceVersion") != live["metadata"].get("resourceVersion"):
                return self._err(409, "resourceVersion conflict")
            desired["status"] = copy.deepcopy(live.get("status", {}))
            if params.get("dryRun") != "All":
                desired["metadata"]["generation"] += 1
                desired["metadata"]["resourceVersion"] = str(int(live["metadata"].get("resourceVersion", "0")) + 1)
                self.objects[path] = desired
            return self._ok(desired)
        return request(self, method, path, **kwargs)

    monkeypatch.setattr(FakeStore, "request", transport)


def setup(env):
    client, store, _, base, pod = env
    deployment = store.objects[DP]
    deployment["metadata"]["resourceVersion"] = "1"
    deployment["spec"].update(
        replicas=2, strategy={"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}}
    )
    deployment["status"].update(
        observedGeneration=deployment["metadata"]["generation"], replicas=2, updatedReplicas=2, availableReplicas=1
    )
    rs = store.objects["/apis/apps/v1/namespaces/default/replicasets/app-rs"]
    rs["spec"]["replicas"] = 2
    rs["metadata"]["ownerReferences"][0]["apiVersion"] = "apps/v1"
    healthy = copy.deepcopy(pod)
    healthy["metadata"].update(name="healthy", uid="healthy")
    healthy["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
    store.put(healthy)
    store.put(
        {
            "apiVersion": "v1",
            "kind": "Node",
            "metadata": {"name": "node"},
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
        }
    )
    response = client.put(
        base,
        json={
            "enabled": True,
            "replace_pods": False,
            "restart_deployments": True,
            "namespaces": ["default"],
            "grace_seconds": 60,
        },
    )
    assert response.status_code == 200, response.text
    return deployment


def pending(env):
    client, _, _, base, _ = env
    setup(env)
    response = client.post(base + "/scan")
    assert response.status_code == 200, response.text
    rows = client.get(base + "/restarts").json()["requests"]
    assert len(rows) == 1, rows
    ident = uuid.UUID(rows[0]["id"])
    with get_session_factory()() as session:
        session.get(Request, ident).first_seen_at = datetime.now(UTC) - timedelta(seconds=61)
        session.commit()
    assert client.post(base + "/scan").status_code == 200
    assert client.get(base + "/restarts").json()["requests"][0]["status"] == "pending"
    return ident


def writes(store):
    return [r for r in store.requests if r[0] == "PUT" and r[1] == DP and not r[2].get("dryRun")]


def complete(store, monkeypatch):
    request = store.request

    def transport(method, path, **kwargs):
        response = request(method, path, **kwargs)
        if method == "PUT" and path == DP and not kwargs.get("params", {}).get("dryRun") and response[0] < 300:
            store.objects[DP]["status"].update(
                availableReplicas=2,
                updatedReplicas=2,
                replicas=2,
                observedGeneration=store.objects[DP]["metadata"]["generation"],
            )
        return response

    monkeypatch.setattr(store, "request", transport)


def test_approval_restart_verify_and_duplicate(environment, monkeypatch):
    client, store, _, base, _ = environment
    ident = pending(environment)
    assert not writes(store)
    assert client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "wrong"}).status_code == 428
    complete(store, monkeypatch)
    response = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert response.status_code == 202, response.text
    assert response.json()["status"] == "succeeded", response.json()
    assert response.json()["result"]["ready"] is True
    again = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert again.json()["id"] == response.json()["id"]
    assert len(writes(store)) == 1
    rows = client.get(base + "/restarts").json()["requests"]
    assert rows[0]["status"] == "succeeded" and rows[0]["attempts_last_day"] == 1
    assert "snapshot" not in rows[0] and "ciphertext" not in rows[0]
    assert not client.get(base).json()["requests"]


@pytest.mark.parametrize(
    "case",
    [
        "one_replica",
        "no_healthy",
        "unavailable",
        "no_surge",
        "paused",
        "rollout",
        "persistent",
        "privileged",
        "pdb",
        "node_down",
    ],
)
def test_unsafe_targets_never_proposed(environment, case):
    client, store, _, base, _ = environment
    deployment = setup(environment)
    if case == "one_replica":
        deployment["spec"]["replicas"] = 1
    elif case == "no_healthy":
        store.objects["/api/v1/namespaces/default/pods/healthy"]["status"] = {}
    elif case == "unavailable":
        deployment["spec"]["strategy"]["rollingUpdate"]["maxUnavailable"] = 1
    elif case == "no_surge":
        deployment["spec"]["strategy"]["rollingUpdate"]["maxSurge"] = 0
    elif case == "paused":
        deployment["spec"]["paused"] = True
    elif case == "rollout":
        deployment["status"]["replicas"] = 3
    elif case == "persistent":
        store.objects["/api/v1/namespaces/default/pods/healthy"]["spec"]["volumes"] = [{"name": "data", "emptyDir": {}}]
    elif case == "privileged":
        deployment["spec"]["template"]["spec"]["hostNetwork"] = True
    elif case == "pdb":
        store.objects["/apis/policy/v1/namespaces/default/poddisruptionbudgets/budget"] = {"spec": {"selector": {}}}
    else:
        store.objects["/api/v1/nodes/node"]["status"] = {}
    response = client.post(base + "/scan")
    assert response.status_code == (409 if case == "node_down" else 200), response.text
    assert client.get(base + "/restarts").json()["requests"] == []
    assert not writes(store)


@pytest.mark.parametrize(
    "selector,labels,expected",
    [
        ({}, {}, True),
        (None, {}, False),
        ({"matchLabels": {"app": "a"}}, {"app": "b"}, False),
        ({"matchExpressions": [{"key": "app", "operator": "In", "values": ["a"]}]}, {"app": "a"}, True),
        ({"matchExpressions": [{"key": "app", "operator": "NotIn", "values": ["a"]}]}, {}, True),
        ({"matchExpressions": [{"key": "app", "operator": "Exists"}]}, {}, False),
        ({"matchExpressions": [{"key": "app", "operator": "DoesNotExist"}]}, {}, True),
        ({"matchLabels": {"pod-template-hash": "old"}}, {}, True),
    ],
)
def test_pdb_selector(selector, labels, expected):
    assert rr.matches(selector, labels) is expected


@pytest.mark.parametrize(
    "case", ["changed", "replaced", "recovered", "expired", "stale", "disabled", "cooldown", "budget"]
)
def test_approval_guards(environment, case):
    client, store, _, base, _ = environment
    ident = pending(environment)
    with get_session_factory()() as session:
        row = session.get(Request, ident)
        if case == "expired":
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        if case == "stale":
            row.last_seen_at = datetime.now(UTC) - timedelta(seconds=181)
        if case in {"cooldown", "budget"}:
            extra = Request(
                organization_id=row.organization_id,
                project_id=row.project_id,
                cluster_id=row.cluster_id,
                namespace=row.namespace,
                deployment_name=row.deployment_name,
                deployment_uid=row.deployment_uid,
                snapshot=row.snapshot,
                status="failed",
                first_seen_at=row.first_seen_at,
                last_seen_at=row.last_seen_at,
                approved_at=datetime.now(UTC) - timedelta(minutes=1 if case == "cooldown" else 90),
                progress={},
            )
            session.add(extra)
            if case == "budget":
                session.add(
                    Request(
                        organization_id=row.organization_id,
                        project_id=row.project_id,
                        cluster_id=row.cluster_id,
                        namespace=row.namespace,
                        deployment_name=row.deployment_name,
                        deployment_uid=row.deployment_uid,
                        snapshot=row.snapshot,
                        status="cancelled",
                        first_seen_at=row.first_seen_at,
                        last_seen_at=row.last_seen_at,
                        approved_at=datetime.now(UTC) - timedelta(minutes=100),
                        progress={},
                    )
                )
        session.commit()
    if case == "changed":
        store.objects[DP]["spec"]["template"]["spec"]["containers"][0]["image"] = "changed:v2"
    elif case == "replaced":
        store.objects[DP]["metadata"]["uid"] = "replacement"
    elif case == "recovered":
        store.objects["/api/v1/namespaces/default/pods/flaky"]["status"]["containerStatuses"][0]["ready"] = True
    elif case == "disabled":
        assert client.put(base, json={"enabled": False}).status_code == 200
    response = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert response.status_code == 409, response.text
    assert not writes(store)


def test_dismiss_and_observation_gap(environment):
    client, _, _, base, _ = environment
    ident = pending(environment)
    with get_session_factory()() as session:
        session.get(Request, ident).last_seen_at = datetime.now(UTC) - timedelta(seconds=181)
        session.commit()
    assert client.post(base + "/scan").status_code == 200
    rows = client.get(base + "/restarts").json()["requests"]
    assert rows[0]["status"] == "observing" and rows[1]["status"] == "revoked"
    assert client.post(f"{base}/restarts/{rows[0]['id']}/dismiss").status_code == 200
    assert client.post(base + "/scan").status_code == 200
    assert len(client.get(base + "/restarts").json()["requests"]) == 2


@pytest.mark.parametrize("case", ["revoked", "disabled_user", "lost_role", "recovered", "source_edit", "cancelled"])
def test_queued_reauthorization_and_recovery(environment, monkeypatch, recording_dispatcher, executor, case):
    from app.api import deps
    from app.modules.organizations.models import User
    from app.orchestration.models import Operation

    client, store, _, base, _ = environment
    ident = pending(environment)
    monkeypatch.setattr(deps, "get_dispatcher", lambda: recording_dispatcher)
    response = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert response.status_code == 202, response.text
    op_id = uuid.UUID(response.json()["id"])
    with get_session_factory()() as session:
        operation = session.get(Operation, op_id)
        user = session.get(User, operation.requested_by_id)
        if case == "disabled_user":
            user.is_active = False
        if case == "lost_role":
            user.is_platform_admin = False
        if case == "cancelled":
            operation.cancel_requested_at = datetime.now(UTC)
        session.commit()
    if case == "revoked":
        assert client.put(base, json={"enabled": False}).status_code == 200
    elif case == "source_edit":
        store.objects[DP]["spec"]["replicas"] = 3
    elif case == "recovered":
        store.objects["/api/v1/namespaces/default/pods/flaky"]["status"]["containerStatuses"][0]["ready"] = True
    executor.execute(op_id)
    with get_session_factory()() as session:
        operation = session.get(Operation, op_id)
        assert operation.status.value == (
            "succeeded" if case == "recovered" else "cancelled" if case == "cancelled" else "failed"
        )
        if case == "recovered":
            assert operation.result["accepted"] is False
    assert not writes(store)


def test_lost_ack_retry_adopts_exact_restart(environment, monkeypatch):
    client, store, _, base, _ = environment
    ident = pending(environment)
    complete(store, monkeypatch)
    transport = store.request
    lost = False

    def lose_reply(method, path, **kwargs):
        nonlocal lost
        response = transport(method, path, **kwargs)
        if not lost and method == "PUT" and path == DP and not kwargs.get("params", {}).get("dryRun"):
            lost = True
            raise ConnectionError("Test-only lost response")
        return response

    monkeypatch.setattr(store, "request", lose_reply)
    response = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert response.status_code == 202 and response.json()["status"] == "failed", response.text
    accepted = copy.deepcopy(store.objects[DP])
    # Expiry blocks new writes, but must not prevent adopting the already accepted exact result.
    with get_session_factory()() as session:
        session.get(Request, ident).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        session.commit()
    response = client.post("/api/v1/operations/" + response.json()["id"] + "/retry")
    assert response.status_code == 202 and response.json()["status"] == "succeeded", response.text
    assert store.objects[DP] == accepted and len(writes(store)) == 1


def test_timeout_retry_keeps_original_timer_and_never_restarts_again(environment, monkeypatch):
    client, store, _, base, _ = environment
    ident = pending(environment)

    def expire_timer(_):
        with get_session_factory()() as session:
            row = session.get(Request, ident)
            row.progress = {**row.progress, "started_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat()}
            session.commit()
        # verify reloads policy/progress on entry; this loop has its own pinned timer.
        raise TimeoutError("Test-only interrupt during wait")

    monkeypatch.setattr(rr.time, "sleep", expire_timer)
    response = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert response.json()["status"] == "failed", response.text
    operation = response.json()["id"]
    accepted = copy.deepcopy(store.objects[DP]["spec"])
    response = client.post(f"/api/v1/operations/{operation}/retry")
    assert response.json()["status"] == "failed"
    assert len(writes(store)) == 1
    store.objects[DP]["status"].update(
        availableReplicas=2, observedGeneration=store.objects[DP]["metadata"]["generation"]
    )
    response = client.post(f"/api/v1/operations/{operation}/retry")
    assert response.json()["status"] == "succeeded", response.text
    assert len(writes(store)) == 1 and store.objects[DP]["spec"] == accepted


def test_cross_runbook_cooldown(environment):
    from app.modules.kubernetes import remediation
    from app.modules.kubernetes.remediation_models import RemediationRequest

    client, _, cluster_id, base, _ = environment
    ident = pending(environment)
    with get_session_factory()() as session:
        row = session.get(Request, ident)
        session.add(
            RemediationRequest(
                organization_id=row.organization_id,
                project_id=row.project_id,
                cluster_id=cluster_id,
                namespace="default",
                pod_name="other",
                pod_uid="other",
                snapshot={"deployment_uid": "deploy"},
                reason="CrashLoopBackOff",
                status="failed",
                first_seen_at=row.first_seen_at,
                last_seen_at=row.last_seen_at,
                approved_at=datetime.now(UTC),
            )
        )
        session.commit()
        assert remediation.cooldown(session, cluster_id, "deploy", 30)
    assert client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"}).status_code == 409


def test_ambiguous_write_cannot_send_another_restart_without_owned_marker(environment, monkeypatch):
    client, store, _, base, _ = environment
    ident = pending(environment)
    original = copy.deepcopy(store.objects[DP])
    request = store.request

    def lose_reply(method, path, **kwargs):
        result = request(method, path, **kwargs)
        if method == "PUT" and path == DP and not kwargs.get("params", {}).get("dryRun"):
            raise ConnectionError("Test-only uncertain write")
        return result

    monkeypatch.setattr(store, "request", lose_reply)
    response = client.post(f"{base}/restarts/{ident}/approve", json={"confirm": "default/app"})
    assert response.json()["status"] == "failed"
    operation = response.json()["id"]
    # An external actor restores content. Absence of the owned marker cannot prove no earlier acceptance.
    store.objects[DP] = original
    assert client.post(f"/api/v1/operations/{operation}/retry").json()["status"] == "failed"
    assert len(writes(store)) == 1


def test_list_items_without_type_meta_match_item_get(environment):
    client, store, _cluster, base, _ = environment
    deployment = setup(environment)
    policy = rr.r.RemediationPolicy.model_validate(client.get(base).json()["policy"])
    full = rr.snapshot(store, deployment, policy)
    listed = copy.deepcopy(deployment)
    listed.pop("apiVersion")
    listed.pop("kind")
    assert rr.snapshot(store, listed, policy) == full
