"""Real database/API/executor coverage of recurring cold-backup authority."""

import copy
import json
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.observability import engine, scheduling
from app.modules.observability import service as recovery
from app.modules.observability.models import ObservabilitySchedule
from app.modules.organizations.models import User
from tests.conftest import RecordingDispatcher
from tests.test_observability import inventory_fixture, setup  # noqa: F401


@pytest.fixture
def env(setup, monkeypatch):
    client, session, principal, svc, cid = setup
    k, objects = inventory_fixture()

    @contextmanager
    def access(*args, **kwargs):
        k.check = kwargs.get("check", lambda: None)
        yield k

    monkeypatch.setattr(recovery, "kube", access)
    calls = []

    def backup(k, plan, root, recipient, token, scope):
        k.check()
        calls.append(token)
        return {"id": token, "status": "complete", "components": {}, "namespace": plan["namespace"]}

    monkeypatch.setattr(engine, "backup", backup)
    return client, session, principal, svc, cid, objects, calls


def review(env):
    response = env[0].post(
        base(env) + "/review", json={"action": "backup", "namespace": "monitoring", "off_host_confirmed": True}
    )
    assert response.status_code == 201, response.text
    return response.json()


def base(env):
    return f"/api/v1/clusters/{env[4]}/observability-recovery"


def approve(env, *, revision=0, **patch):
    viewed = review(env)
    body = {
        "review_id": viewed["id"],
        "revision": revision,
        "rule": {"timezone": "UTC", "time": "03:00"},
        "confirm": "monitoring",
        "acknowledge_recurring_backups": True,
        **patch,
    }
    response = env[0].post(base(env) + "/schedules", json=body)
    assert response.status_code == 200, response.text
    return response.json(), viewed


def due(state, *, age=0):
    now = datetime.now(UTC)
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        row.next_run_at = now - timedelta(seconds=age)
        session.commit()
    return now


def fire(state, *, dispatcher=None, now=None):
    report = scheduling.tick(
        get_session_factory(), dispatcher=dispatcher or RecordingDispatcher(), now=now or due(state)
    )
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        return report, row.last_operation_id


def test_encrypted_authority_fresh_reviews_and_duplicate_ticks(env, executor):
    state, reviewed = approve(env)
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        config = json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))
        assert config["input"]["off_host_confirmed"] and config["binding"]["namespace_uid"] == "namespace"
        assert b"namespace_uid" not in row.ciphertext
        session.get(CustomResourceReview, uuid.UUID(reviewed["id"])).expires_at = datetime.now(UTC) - timedelta(days=1)
        session.commit()
    now = due(state)
    report, op_id = fire(state, now=now)
    assert report["queued"] == 1
    executor.execute(op_id)
    op = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert op["status"] == "succeeded", op
    assert len(env[-1]) == 1 and env[-1][0] != reviewed["id"]
    assert scheduling.tick(get_session_factory(), now=now)["queued"] == 0
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        assert row.last_completed_operation_id == op_id
    _, second = fire(state)
    executor.execute(second)
    assert second != op_id and len(set(env[-1])) == 2


@pytest.mark.parametrize(
    "patch,status",
    [
        ({"confirm": "wrong"}, 428),
        ({"acknowledge_recurring_backups": False}, 428),
        ({"acknowledge_recurring_backups": "yes"}, 422),
        ({"revision": 1}, 409),
        ({"rule": {"timezone": "No/Zone", "time": "03:00"}}, 422),
        ({"rule": {"timezone": "UTC", "time": "25:00"}}, 422),
        ({"rule": {"timezone": "UTC", "time": "03:00", "weekdays": [True]}}, 422),
        ({"rule": {"timezone": "UTC", "time": "03:00", "weekdays": []}}, 422),
    ],
)
def test_invalid_recurring_approval(env, patch, status):
    r = review(env)
    response = env[0].post(
        base(env) + "/schedules",
        json={
            "review_id": r["id"],
            "revision": 0,
            "rule": {"timezone": "UTC", "time": "03:00"},
            "confirm": "monitoring",
            "acknowledge_recurring_backups": True,
            **patch,
        },
    )
    assert response.status_code == status, response.text
    assert env[-1] == []


def test_review_cannot_be_reused_manually_or_for_resume(env):
    state, r = approve(env)
    assert env[0].post(base(env) + f"/reviews/{r['id']}/approve", json={"confirm": "monitoring"}).status_code == 409
    response = env[0].post(
        base(env) + "/schedules",
        json={
            "review_id": r["id"],
            "revision": 1,
            "rule": state["rule"],
            "confirm": "monitoring",
            "acknowledge_recurring_backups": True,
        },
    )
    assert response.status_code == 409


def test_pause_blocks_queued_run_and_stale_revision(env, executor):
    state, _ = approve(env)
    _, op = fire(state)
    response = env[0].post(base(env) + f"/schedules/{state['id']}/pause", json={"revision": 1})
    assert response.status_code == 200 and not response.json()["enabled"]
    assert env[0].post(base(env) + f"/schedules/{state['id']}/pause", json={"revision": 1}).status_code == 409
    executor.execute(op)
    assert env[-1] == []
    assert env[0].get("/api/v1/operations/" + str(op)).json()["status"] == "failed"


@pytest.mark.parametrize(
    "change", ["deployment", "pvc", "pv", "node", "namespace", "config", "repository", "recipient", "helper"]
)
def test_changed_source_or_repository_refuses_backup_and_pauses(env, executor, monkeypatch, change):
    state, _ = approve(env)
    _, op = fire(state)
    objects = env[5]
    if change == "deployment":
        objects["deployments"][0]["metadata"]["uid"] = "replaced"
    if change == "pvc":
        objects["pvc"][0]["metadata"]["uid"] = "replaced"
    if change == "pv":
        objects["pv"][0]["metadata"]["uid"] = "replaced"
    if change == "node":
        objects["nodes"][0]["metadata"]["uid"] = "replaced"
    if change == "namespace":
        objects["namespace"][0]["metadata"]["uid"] = "replaced"
    if change == "config":
        objects["configmaps"][0]["data"]["new"] = "changed-secret-sentinel"
    if change in ["repository", "recipient"]:
        settings = recovery.get_settings()
        setattr(
            settings,
            "observability_directory" if change == "repository" else "observability_recipient",
            str(recovery.Path(settings.observability_directory) / "different")
            if change == "repository"
            else "new-recipient",
        )
    if change == "helper":
        monkeypatch.setattr(engine, "file_hash", lambda _: "changed-helper")
    executor.execute(op)
    assert not env[-1]
    saved = env[0].get(base(env) + "/schedules").json()[0]
    assert not saved["enabled"] and saved["last_completed_status"] == "failed"
    assert "changed-secret-sentinel" not in json.dumps(saved)


def test_disabled_approver_before_dispatch(env):
    state, _ = approve(env)
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        session.get(User, row.approved_by_id).is_active = False
        session.commit()
    report, op = fire(state)
    assert report["disabled"] == 1 and op is None


def test_disabled_approver_after_queue(env, executor):
    state, _ = approve(env)
    _, op = fire(state)
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        session.get(User, row.approved_by_id).is_active = False
        session.commit()
    executor.execute(op)
    assert env[-1] == []


def test_missed_and_busy_occurrences_are_not_replayed(env):
    state, _ = approve(env)
    now = due(state, age=121)
    report, _ = fire(state, now=now)
    assert report["skipped"] == 1 and not env[-1]
    _, op = fire(state)
    assert op is not None
    now = due(state)
    report, _ = fire(state, now=now)
    assert (
        report["skipped"] == 1
        and env[0].get(base(env) + "/schedules").json()[0]["observation"]["status"] == "Skipped busy cluster"
    )


def test_freshness_is_scoped_and_does_not_use_incomplete_or_other_namespace():
    now = datetime.now(UTC)
    cid = uuid.uuid4()
    point = {
        "id": "right",
        "cluster_id": str(cid),
        "namespace": "monitoring",
        "data_at": (now - timedelta(hours=2)).isoformat(),
    }
    assert scheduling.freshness([point], cid, "monitoring", 1, now)["freshness"] == "Stale"
    assert scheduling.freshness([point], cid, "monitoring", 24, now)["freshness"] == "Fresh"
    assert scheduling.freshness([point], cid, "elsewhere", 24, now)["freshness"] == "Missing"
    assert scheduling.freshness([point], uuid.uuid4(), "monitoring", 24, now)["freshness"] == "Missing"


def test_failure_and_missing_backup_notification_summaries(env, executor):
    state, _ = approve(env)
    _, op = fire(state)
    env[5]["namespace"][0]["metadata"]["uid"] = "replacement"
    executor.execute(op)
    with get_session_factory()() as session:
        cluster = session.get(__import__("app.modules.cluster_lifecycle.models", fromlist=["Cluster"]).Cluster, env[4])
        report = scheduling.notification_report(session, get_secret_store(), cluster)
        assert any(f["title"] == "Scheduled monitoring backup failed" for f in report["findings"])
        assert report["coverage"]["backups"] == "ok"
        assert all(f["source"] == "backups" for f in report["findings"])


def test_schedule_binding_is_order_independent_and_sensitive_to_config(env):
    body = recovery.RecoveryInput(namespace="monitoring", off_host_confirmed=True)
    _, _, payload, _ = recovery.build_review(env[3], env[2], env[4], body)
    other = copy.deepcopy(payload)
    other["plan"]["objects"].reverse()
    assert scheduling.binding(payload) == scheduling.binding(other)
    other["plan"]["objects"].append({"kind": "Secret", "data": {"value": "private-sentinel"}})
    assert scheduling.binding(payload) != scheduling.binding(other)


def test_concurrent_ticks_queue_exactly_one_operation(env):
    from concurrent.futures import ThreadPoolExecutor

    state, _ = approve(env)
    now = due(state)
    dispatcher = RecordingDispatcher()
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(
            pool.map(lambda _: scheduling.tick(get_session_factory(), dispatcher=dispatcher, now=now), range(2))
        )
    assert sum(r["queued"] for r in reports) == 1 and len(dispatcher.dispatched) == 1


def test_queue_outage_retains_one_pending_operation(env, executor):
    state, _ = approve(env)
    report, op = fire(state, dispatcher=RecordingDispatcher(fail=True))
    assert report["queued"] == 1
    assert scheduling.tick(get_session_factory())["queued"] == 0
    executor.execute(op)
    assert len(env[-1]) == 1


def test_inline_completion_records_terminal_state(env, executor):
    from app.orchestration.dispatch import InlineDispatcher

    state, _ = approve(env)
    report, op = fire(state, dispatcher=InlineDispatcher(executor.execute))
    assert report["queued"] == 1
    saved = env[0].get(base(env) + "/schedules").json()[0]
    assert saved["last_completed_operation_id"] == str(op) and saved["last_completed_status"] == "succeeded"


def test_pause_during_started_backup_allows_source_resumption(env, executor, monkeypatch):
    state, _ = approve(env)
    _, op = fire(state)

    def backup(k, plan, root, recipient, token, scope):
        response = env[0].post(base(env) + f"/schedules/{state['id']}/pause", json={"revision": 1})
        assert response.status_code == 200
        k.check()  # Source cleanup/resumption must still be authorized after pause.
        env[-1].append(token)
        return {"id": token, "status": "complete"}

    monkeypatch.setattr(engine, "backup", backup)
    executor.execute(op)
    saved = env[0].get(base(env) + "/schedules").json()[0]
    assert not saved["enabled"] and saved["next_run_at"] is None and saved["last_completed_status"] == "succeeded"


def test_active_operation_blocks_reapproval(env):
    state, _ = approve(env)
    fresh = review(env)
    fire(state)
    response = env[0].post(
        base(env) + "/schedules",
        json={
            "review_id": fresh["id"],
            "revision": 1,
            "rule": state["rule"],
            "confirm": "monitoring",
            "acknowledge_recurring_backups": True,
        },
    )
    assert response.status_code == 409


def test_lost_failure_hook_cannot_repeat_backup(env, executor):
    state, _ = approve(env)
    _, op = fire(state)
    env[5]["namespace"][0]["metadata"]["uid"] = "replaced"
    executor.execute(op)
    with get_session_factory()() as session:
        row = session.get(ObservabilitySchedule, uuid.UUID(state["id"]))
        row.enabled = True
        row.last_completed_operation_id = None
        session.commit()
    report, _ = fire(state)
    assert report["disabled"] == 1 and report["queued"] == 0 and not env[-1]


@pytest.mark.parametrize("role", ["viewer", "operator"])
def test_non_administrator_cannot_inspect_or_configure_schedules(env, role):
    from dataclasses import replace

    from app.core.errors import PermissionDeniedError

    with pytest.raises(PermissionDeniedError):
        scheduling.inventory(env[3], replace(env[2], roles=frozenset({role})), env[4])


def test_platform_recovery_pauses_recurring_exports(env):
    from app.db.session import get_engine
    from app.modules.backups.platform import _pause_recovered_backup_schedules

    approve(env)
    with get_engine().begin() as connection:
        _pause_recovered_backup_schedules(connection.connection.driver_connection)
    saved = env[0].get(base(env) + "/schedules").json()[0]
    assert not saved["enabled"] and saved["next_run_at"] is None and saved["revision"] == 2
    assert saved["observation"]["status"] == "Reapproval required"


def test_old_platform_archive_without_schedule_table_is_compatible():
    from types import SimpleNamespace

    from app.modules.backups.platform import _pause_recovered_backup_schedules

    calls = []

    def execute(sql):
        calls.append(sql)
        return SimpleNamespace(fetchone=lambda: (None,))

    _pause_recovered_backup_schedules(SimpleNamespace(execute=execute))
    assert len(calls) == 1


def test_repository_outage_cannot_suppress_backup_failure(env, executor, monkeypatch):
    from app.core.errors import InvalidStateError
    from app.modules.cluster_lifecycle.models import Cluster

    state, _ = approve(env)
    _, operation = fire(state)
    env[5]["namespace"][0]["metadata"]["uid"] = "replaced"
    executor.execute(operation)

    def unavailable():
        raise InvalidStateError("Private repository configuration unavailable")

    monkeypatch.setattr(recovery, "configured", unavailable)
    with get_session_factory()() as session:
        cluster = session.get(Cluster, env[4])
        report = scheduling.notification_report(session, get_secret_store(), cluster)
        assert report["coverage"]["backups"] == "unavailable"
        assert any(f["title"] == "Scheduled monitoring backup failed" for f in report["findings"])
