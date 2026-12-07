"""Health acceptance: controlled time, retained failures, partial sources and isolation."""

import copy
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster, ClusterLifecycleState
from app.modules.kubernetes import reads, service, views
from app.modules.kubernetes.client import ClusterAuthError, ClusterUnreachableError
from app.modules.kubernetes.health import observation
from tests.fake_kube import FakeKube, kubeconfig_text
from tests.test_kubernetes import import_cluster, kube  # noqa: F401

NOW = datetime(2026, 12, 7, 16, tzinfo=UTC)


@pytest.mark.parametrize(
    "seconds,state", [(0, "current"), (180, "current"), (180.001, "stale"), (86400, "stale"), (-1, "unknown")]
)
def test_freshness_boundary(seconds, state):
    result = observation(
        {"health": {"api_ready": True}, "observed_at": (NOW - timedelta(seconds=seconds)).isoformat()}, now=NOW
    )
    assert result["state"] == state and result["stale_after_seconds"] == 180


@pytest.mark.parametrize("value", [None, "invalid", "2026-12-07T16:00:00"])
def test_missing_malformed_or_naive_timestamp_is_unknown(value):
    assert observation({"health": {"api_ready": True}, "observed_at": value}, now=NOW)["state"] == "unknown"
    assert observation({}, now=NOW)["state"] == "unknown"


@pytest.mark.parametrize("state", ["provisioning", "upgrading", "deleting", "deleted", "error"])
def test_observation_does_not_overwrite_lifecycle_work(state):
    cluster = Cluster(lifecycle_state=ClusterLifecycleState(state), status_detail={})
    summary = reads.summary(FakeKube())
    service.record_observation(cluster, summary, None)
    service.record_observation(cluster, None, ClusterUnreachableError("offline"))
    assert cluster.lifecycle_state.value == state
    assert cluster.status_detail["health"] and observation(cluster.status_detail)["state"] == "unavailable"


def test_initial_degraded_failure_and_recovery_with_controlled_clock(monkeypatch):
    monkeypatch.setattr(service, "_now", lambda: NOW)
    cluster = Cluster(lifecycle_state=ClusterLifecycleState.PENDING, status_detail={})
    fake = FakeKube()
    fake.ready = False
    service.record_observation(cluster, reads.summary(fake), None)
    assert cluster.lifecycle_state == ClusterLifecycleState.DEGRADED
    saved = copy.deepcopy(cluster.status_detail["health"])
    monkeypatch.setattr(service, "_now", lambda: NOW + timedelta(seconds=30))
    service.record_observation(cluster, None, ClusterAuthError("Denied", details={"category": "permission"}))
    assert cluster.status_detail["health"] == saved
    assert cluster.status_detail["observed_at"] == NOW.isoformat()
    assert cluster.status_detail["health_error"]["category"] == "permission"
    assert observation(cluster.status_detail, now=NOW + timedelta(seconds=30))["state"] == "unavailable"
    fake.ready = True
    service.record_observation(cluster, reads.summary(fake), None)
    assert cluster.lifecycle_state == ClusterLifecycleState.ACTIVE
    assert "health_error" not in cluster.status_detail
    assert observation(cluster.status_detail, now=NOW + timedelta(seconds=30))["state"] == "current"


@pytest.mark.parametrize("path", ["/readyz", "/apis/metrics.k8s.io/v1beta1/nodes"])
def test_optional_permission_failure_preserves_core_health(path):
    class Restricted(FakeKube):
        def request(self, method, requested, **kwargs):
            if requested == path:
                raise ClusterAuthError("Kubernetes permission denied", details={"http_status": 403})
            return super().request(method, requested, **kwargs)

    result = reads.summary(Restricted())
    assert result["nodes"]["total"] == 2 and result["pods"]["total"] == 3 and result["partial"]
    source = "readiness" if path == "/readyz" else "metrics"
    assert result["sources"][source]["state"] == "forbidden"
    if source == "readiness":
        assert result["api_ready"] is None and views.health_state(result) == "degraded"
        assert not any(a["message"].startswith("API server not ready:") for a in result["alerts"])
    else:
        assert result["cpu"]["used_m"] is None and result["memory"]["used_bytes"] is None


def test_health_budget_bounds_paginated_reads(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(reads.time, "monotonic", lambda: clock[0])

    class Paged:
        def request(self, method, path, **kwargs):
            assert kwargs["timeout"] <= 10 and kwargs["max_response_bytes"] == 8 * 1024 * 1024
            clock[0] += 11
            return 200, b'{"items":[],"metadata":{"continue":"more"}}'

    with pytest.raises(ClusterUnreachableError, match="time budget"):
        reads.nodes(reads.HealthAPI(Paged()))


def test_live_read_and_inventory_freshness_are_distinct(client, kube):
    cid = import_cluster(client)["cluster_id"]
    live = client.get(f"/api/v1/clusters/{cid}/health").json()
    assert live["observation"]["source"] == "live" and live["observation"]["state"] == "current"
    with get_session_factory()() as db:
        row = db.get(Cluster, uuid.UUID(cid))
        detail = dict(row.status_detail)
        detail["observed_at"] = (datetime.now(UTC) - timedelta(seconds=181)).isoformat()
        row.status_detail = detail
        db.commit()
    stored = client.get(f"/api/v1/clusters/{cid}").json()
    assert stored["health_observation"]["source"] == "stored" and stored["health_observation"]["state"] == "stale"
    assert client.get("/api/v1/clusters").json()[0]["health_observation"]["state"] == "stale"
    kube.unreachable = True
    assert client.get(f"/api/v1/clusters/{cid}/health").status_code == 503
    failed = client.get(f"/api/v1/clusters/{cid}").json()
    assert failed["health"] == stored["health"] and failed["health_observation"]["state"] == "unavailable"
    kube.unreachable = False
    assert client.get(f"/api/v1/clusters/{cid}/health").json()["observation"]["state"] == "current"


def test_slow_probe_does_not_delay_fast_probe_commit(client, kube, monkeypatch):
    slow = import_cluster(client, name="slow")["cluster_id"]
    fast = import_cluster(client, name="fast")["cluster_id"]
    entered, release, fast_done = threading.Event(), threading.Event(), threading.Event()
    summary = reads.summary(kube)
    summary["probe_marker"] = "fast-finished"

    def fake_summary(api):
        if api == "slow":
            entered.set()
            assert release.wait(10)
            raise ClusterUnreachableError("slow offline")
        fast_done.set()
        return summary

    monkeypatch.setattr(service, "api_for", lambda db, store, cluster: cluster.name)
    monkeypatch.setattr(reads, "summary", fake_summary)
    outcome = []
    thread = threading.Thread(target=lambda: outcome.append(service.probe_clusters(get_session_factory(), None)))
    thread.start()
    try:
        assert entered.wait(5) and fast_done.wait(5)
        committed = False
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with get_session_factory()() as db:
                committed = (db.get(Cluster, uuid.UUID(fast)).status_detail.get("health") or {}).get(
                    "probe_marker"
                ) == "fast-finished"
            if committed:
                break
            time.sleep(0.02)
        assert committed, "Healthy probe must commit before the slow probe is released"
        # Inventory routes are database-only, even while a probe is blocked.
        assert client.get("/api/v1/clusters").status_code == 200
        assert client.get(f"/api/v1/clusters/{fast}").status_code == 200
    finally:
        release.set()
        thread.join(10)
    assert outcome == [{"ok": 1, "unreachable": 1}]
    with get_session_factory()() as db:
        rows = {str(c.id): c for c in db.scalars(select(Cluster))}
        assert rows[fast].status_detail["health"] and rows[slow].status_detail["health_error"]


def test_live_read_preserves_concurrent_lifecycle_transition(client, kube, monkeypatch):
    cid = import_cluster(client)["cluster_id"]
    summary = reads.summary(kube)

    def during_read(api):
        with get_session_factory()() as db:
            db.get(Cluster, uuid.UUID(cid)).lifecycle_state = ClusterLifecycleState.UPGRADING
            db.commit()
        return summary

    monkeypatch.setattr(reads, "summary", during_read)
    assert client.get(f"/api/v1/clusters/{cid}/health").status_code == 200
    assert client.get(f"/api/v1/clusters/{cid}").json()["lifecycle_state"] == "upgrading"


def test_inflight_read_cannot_restore_health_after_credential_rotation(client, kube, monkeypatch):
    cid = import_cluster(client)["cluster_id"]
    summary = reads.summary(kube)
    with get_session_factory()() as db:
        credential_id = db.get(Cluster, uuid.UUID(cid)).access_credential_id

    def during_read(api):
        response = client.put(
            f"/api/v1/credentials/{credential_id}/secret", json={"secret_value": kubeconfig_text(auth="token")}
        )
        assert response.status_code == 200
        return summary

    monkeypatch.setattr(reads, "summary", during_read)
    assert client.get(f"/api/v1/clusters/{cid}/health").status_code == 409
    detail = client.get(f"/api/v1/clusters/{cid}").json()
    assert detail["health"] is None and detail["health_error"]["code"] == "credentials_updated"


def test_unexpected_live_failure_is_safe_and_retains_last_known_data(client, kube, monkeypatch):
    cid = import_cluster(client)["cluster_id"]

    def broken(api):
        raise ValueError("private-error-sentinel")

    monkeypatch.setattr(reads, "summary", broken)
    response = client.get(f"/api/v1/clusters/{cid}/health")
    assert response.status_code == 502 and "private-error-sentinel" not in response.text
    detail = client.get(f"/api/v1/clusters/{cid}").json()
    assert detail["health"] and detail["health_observation"]["state"] == "unavailable"
