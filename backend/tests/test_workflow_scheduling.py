"""Recurring authority and timezone scheduling through real DB/API/executor."""

import copy
import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.custom_workflows import scheduling as schedules
from app.modules.custom_workflows.models import WorkflowSchedule
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.modules.organizations.models import User
from app.orchestration.models import Operation
from tests.conftest import RecordingDispatcher
from tests.test_advanced_automation import DEPLOY, env, workflow_base  # noqa: F401
from tests.test_identity import identity  # noqa: F401
from tests.test_workflow_branching import create, doc, review


def approve(env, definition=None):
    path = create(env, definition)
    reviewed = review(env, path)
    response = env[0].post(
        path + "/schedule",
        json={
            "review_id": reviewed["id"],
            "revision": 0,
            "rule": {"timezone": "America/New_York", "time": "09:00", "weekdays": [1, 2, 3, 4, 5]},
            "confirm": "branch-check",
            "acknowledge_recurring_mutations": True,
        },
    )
    assert response.status_code == 200, response.text
    return path, response.json(), reviewed


def due(state, seconds=0):
    now = datetime.now(UTC)
    with get_session_factory()() as session:
        row = session.get(WorkflowSchedule, uuid.UUID(state["id"]))
        row.next_run_at = now - timedelta(seconds=seconds)
        session.commit()
    return now


def fire(state, dispatcher=None, now=None):
    report = schedules.tick(get_session_factory(), dispatcher=dispatcher, now=now or due(state))
    with get_session_factory()() as session:
        row = session.get(WorkflowSchedule, uuid.UUID(state["id"]))
        op = session.get(Operation, row.last_operation_id) if row.last_operation_id else None
        return report, op.id if op else None


@pytest.mark.parametrize(
    ("zone", "time", "after", "expected"),
    [
        ("America/New_York", "02:30", "2026-03-08T06:00:00+00:00", "2026-03-09T06:30:00+00:00"),
        ("America/New_York", "01:30", "2026-11-01T05:00:00+00:00", "2026-11-01T05:30:00+00:00"),
        ("America/New_York", "01:30", "2026-11-01T05:45:00+00:00", "2026-11-02T06:30:00+00:00"),
        ("Asia/Kathmandu", "09:00", "2026-11-30T00:00:00+00:00", "2026-11-30T03:15:00+00:00"),
        ("UTC", "09:00", "2026-11-30T09:00:00+00:00", "2026-12-01T09:00:00+00:00"),
    ],
)
def test_dst_and_exact_next_occurrence(zone, time, after, expected):
    rule = schedules.Rule(timezone=zone, time=time)
    assert schedules.next_occurrence(rule, datetime.fromisoformat(after)) == datetime.fromisoformat(expected)


def test_weekdays_skip_weekend():
    rule = schedules.Rule(timezone="UTC", time="09:00", weekdays=[1])
    assert schedules.next_occurrence(rule, datetime(2026, 11, 30, 10, tzinfo=UTC)) == datetime(
        2026, 12, 7, 9, tzinfo=UTC
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"timezone": "bogus/place"},
        {"time": "25:00"},
        {"weekdays": []},
        {"weekdays": [1, 1]},
        {"weekdays": [0]},
        {"weekdays": [True]},
        {"cron": "* * * * *"},
    ],
)
def test_invalid_rule(changes):
    with pytest.raises(ValidationError):
        schedules.Rule.model_validate({"timezone": "UTC", "time": "09:00", **changes})


def test_schedule_fresh_plans_frozen_inputs_branches_and_duplicate_ticks(env):
    path, state, reviewed = approve(env)
    original = copy.deepcopy(env[2].objects[DEPLOY])
    with get_session_factory()() as session:
        row = session.get(WorkflowSchedule, uuid.UUID(state["id"]))
        config = json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))
        assert config["inputs"] == {"deploy": True} and config["targets"] == {DEPLOY: original["metadata"]["uid"]}
        assert b"inputs" not in row.ciphertext
        # Recurring approval is distinct from the original 15-minute manual review.
        review_row = session.get(CustomResourceReview, uuid.UUID(reviewed["id"]))
        review_row.expires_at = datetime.now(UTC) - timedelta(days=1)
        session.commit()
    # Current target content can change, but UID cannot: fresh dry runs precede each run.
    env[2].objects[DEPLOY]["spec"]["replicas"] = 7
    now = due(state)
    report, op_id = fire(state, now=now)
    assert report["queued"] == 1, report
    op = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert op["status"] == "succeeded", op
    assert op["steps"][0]["key"] == "review"
    assert op["result"]["skipped_steps"] == 1
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 3
    assert schedules.tick(get_session_factory(), now=now)["queued"] == 0
    history = env[0].get(path + "/history").json()
    assert history[0]["summary"]["scheduled"] and history[0]["operation_id"] == str(op_id)
    # Next occurrence gets a new review/marker, not a replay of the old review.
    _, second = fire(state)
    assert second != op_id
    assert env[0].get("/api/v1/operations/" + str(second)).json()["status"] == "succeeded"


def test_pause_blocks_queued_run_and_resume_needs_new_review(env, executor):
    path, state, reviewed = approve(env)
    _, op_id = fire(state, RecordingDispatcher())
    response = env[0].post(path + "/schedule/pause", json={"revision": 1})
    assert response.status_code == 200 and not response.json()["enabled"]
    executor.execute(op_id)
    op = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert op["status"] == "failed" and op["steps"][0]["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 0
    response = env[0].post(
        path + "/schedule",
        json={
            "review_id": reviewed["id"],
            "revision": 2,
            "rule": {"timezone": "UTC", "time": "10:00"},
            "confirm": "branch-check",
            "acknowledge_recurring_mutations": True,
        },
    )
    assert response.status_code == 409
    assert env[0].post(path + "/schedule/pause", json={"revision": 1}).status_code == 409


def test_target_replacement_refuses_all_writes(env):
    _, state, _ = approve(env)
    env[2].objects[DEPLOY]["metadata"]["uid"] = str(uuid.uuid4())
    _, op_id = fire(state)
    op = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert op["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 0


def test_template_edit_disables_schedule(env):
    path, state, _ = approve(env)
    now = due(state)
    response = env[0].put(
        path, json={"name": "branch-check", "generation": 1, "document": "steps:\n  - action: cluster.check"}
    )
    assert response.status_code == 200
    report = schedules.tick(get_session_factory(), now=now)
    assert report["disabled"] == 1
    saved = env[0].get(path + "/schedule").json()
    assert not saved["enabled"] and saved["observation"]["status"] == "Reapproval required"


def test_approver_disabled_before_dispatch(env):
    _, state, _ = approve(env)
    with get_session_factory()() as session:
        row = session.get(WorkflowSchedule, uuid.UUID(state["id"]))
        session.get(User, row.approved_by_id).is_active = False
        session.commit()
    report, _ = fire(state)
    assert report["disabled"] == 1 and report["queued"] == 0


def test_approver_disabled_after_queue(env, executor):
    _, state, _ = approve(env)
    _, op_id = fire(state, RecordingDispatcher())
    with get_session_factory()() as session:
        row = session.get(WorkflowSchedule, uuid.UUID(state["id"]))
        session.get(User, row.approved_by_id).is_active = False
        session.commit()
    executor.execute(op_id)
    with get_session_factory()() as session:
        assert session.get(Operation, op_id).status == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 0


def test_missed_occurrence_is_skipped_without_catchup(env):
    path, state, _ = approve(env)
    now = due(state, 121)
    report, op = fire(state, now=now)
    assert report["skipped"] == 1 and op is None
    saved = env[0].get(path + "/schedule").json()
    assert saved["observation"]["status"] == "Skipped missed occurrence"
    assert datetime.fromisoformat(saved["next_run_at"]) > now


def test_cluster_busy_skips_occurrence_without_overlap(env):
    path, state, _ = approve(env)
    dispatcher = RecordingDispatcher()
    _, first = fire(state, dispatcher)
    report, second = fire(state, dispatcher)
    assert report["skipped"] == 1 and first == second
    assert env[0].get(path + "/schedule").json()["observation"]["status"] == "Skipped busy cluster"
    assert len(dispatcher.dispatched) == 1


def test_dispatch_failure_keeps_durable_operation_and_advanced_cursor(env, executor):
    _, state, _ = approve(env)
    report, op_id = fire(state, RecordingDispatcher(fail=True))
    assert report["queued"] == 1
    op = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert op["status"] == "pending"
    assert schedules.tick(get_session_factory())["queued"] == 0
    executor.execute(op_id)
    assert env[0].get("/api/v1/operations/" + str(op_id)).json()["status"] == "succeeded"


def test_delete_cascades_schedule_and_queued_run_fails(env, executor):
    path, state, _ = approve(env)
    _, op_id = fire(state, RecordingDispatcher())
    assert env[0].post(path + "/forget", json={"confirm": "branch-check"}).status_code == 200
    with get_session_factory()() as session:
        assert session.get(WorkflowSchedule, uuid.UUID(state["id"])) is None
    executor.execute(op_id)
    assert env[0].get("/api/v1/operations/" + str(op_id)).json()["status"] == "failed"


def test_approval_requires_explicit_confirmation_and_current_review(env):
    path = create(env)
    reviewed = review(env, path)
    body = {
        "review_id": reviewed["id"],
        "revision": 0,
        "rule": {"timezone": "UTC", "time": "09:00"},
        "confirm": "wrong",
        "acknowledge_recurring_mutations": True,
    }
    assert env[0].post(path + "/schedule", json=body).status_code == 428
    body.update(confirm="branch-check", acknowledge_recurring_mutations=False)
    assert env[0].post(path + "/schedule", json=body).status_code == 428
    body["acknowledge_recurring_mutations"] = True
    with get_session_factory()() as session:
        session.get(CustomResourceReview, uuid.UUID(reviewed["id"])).expires_at = datetime.now(UTC) - timedelta(
            seconds=1
        )
        session.commit()
    assert env[0].post(path + "/schedule", json=body).status_code == 409


def test_duplicate_concurrent_ticks_create_one_occurrence(env):
    from concurrent.futures import ThreadPoolExecutor

    _, state, _ = approve(env)
    now = due(state)
    dispatcher = RecordingDispatcher()
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(
            pool.map(lambda _: schedules.tick(get_session_factory(), dispatcher=dispatcher, now=now), range(2))
        )
    assert sum(r["queued"] for r in reports) == 1
    assert len(dispatcher.dispatched) == 1


@pytest.mark.parametrize("redo_prepare", [False, True])
def test_failed_wait_retry_reuses_review_decisions_and_accepted_writes(env, monkeypatch, redo_prepare):
    _, state, _ = approve(env)
    env[2].objects[DEPLOY]["status"]["readyReplicas"] = 0
    _, op_id = fire(state)
    op_path = "/api/v1/operations/" + str(op_id)
    failed = env[0].get(op_path).json()
    assert failed["status"] == "failed"
    accepted = env[2].objects[DEPLOY]["spec"]["replicas"]
    checkpoint_start = 1 if redo_prepare else 0
    checkpoints = [(s["key"], s["finished_at"], s["attempts"]) for s in failed["steps"][checkpoint_start:-1]]
    if redo_prepare:
        from app.orchestration.models import OperationStep, StepStatus

        with get_session_factory()() as session:
            checkpoint = session.scalar(
                select(OperationStep).where(OperationStep.operation_id == op_id, OperationStep.key == "review")
            )
            checkpoint.status = StepStatus.FAILED
            session.commit()
    env[2].objects[DEPLOY]["status"]["readyReplicas"] = 3

    def refuse(*args, **kwargs):
        raise AssertionError("Retry must reuse the original run review")

    monkeypatch.setattr(schedules.wf, "build_review", refuse)
    assert env[0].post(op_path + "/retry").status_code == 202
    succeeded = env[0].get(op_path).json()
    assert succeeded["status"] == "succeeded", succeeded
    assert [(s["key"], s["finished_at"], s["attempts"]) for s in succeeded["steps"][checkpoint_start:-1]] == checkpoints
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == accepted


def test_pause_after_first_action_stops_next_action(env, monkeypatch):
    from app.modules.custom_workflows import service as workflows

    path, state, _ = approve(env)
    original = workflows.perform_step

    def action(ctx, api, payload, spec, item, step):
        value = original(ctx, api, payload, spec, item, step)
        if step.action == "cluster.check":
            response = env[0].post(path + "/schedule/pause", json={"revision": 1})
            assert response.status_code == 200
        return value

    monkeypatch.setattr(workflows, "perform_step", action)
    _, op_id = fire(state)
    assert env[0].get("/api/v1/operations/" + str(op_id)).json()["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 0


def test_schedule_roles_and_queued_admin_revocation(identity, executor):
    import yaml

    from app.modules.kubernetes import client as kc
    from tests.fake_kube import kubeconfig_text
    from tests.test_advanced_automation import AutomationStore

    store = AutomationStore()
    kc.set_client_factory(store.factory)
    try:
        client, headers = identity.client, identity.bearer()
        identity.role("org-admin")
        imported = client.post(
            "/api/v1/clusters/import", headers=headers, json={"name": "schedule-roles", "kubeconfig": kubeconfig_text()}
        )
        base = "/api/v1/clusters/" + imported.json()["cluster_id"] + "/custom-workflows"
        created = client.post(base, headers=headers, json={"name": "schedule-roles", "document": yaml.safe_dump(doc())})
        path = base + "/" + created.json()["id"]
        reviewed = client.post(path + "/review", headers=headers, json={"generation": 1, "inputs": {}}).json()
        body = {
            "review_id": reviewed["id"],
            "revision": 0,
            "rule": {"timezone": "UTC", "time": "09:00"},
            "confirm": "schedule-roles",
            "acknowledge_recurring_mutations": True,
        }
        identity.role("operator")
        assert client.post(path + "/schedule", headers=headers, json=body).status_code == 403
        identity.role("org-admin")
        approved = client.post(path + "/schedule", headers=headers, json=body)
        assert approved.status_code == 200, approved.text
        state = approved.json()
        _, op_id = fire(state, RecordingDispatcher())
        identity.role("viewer")
        assert client.get(path + "/schedule", headers=headers).status_code == 200
        assert client.post(path + "/schedule/pause", headers=headers, json={"revision": 1}).status_code == 403
        executor.execute(op_id)
        result = client.get("/api/v1/operations/" + str(op_id), headers=headers).json()
        assert result["status"] == "failed" and store.objects[DEPLOY]["spec"]["replicas"] == 0
        report, _ = fire(state)
        assert report["disabled"] == 1
    finally:
        kc.set_client_factory(None)


def test_queued_occurrence_past_start_window_cannot_start_late(env, executor):
    _, state, _ = approve(env)
    _, op_id = fire(state, RecordingDispatcher())
    with get_session_factory()() as session:
        operation = session.get(Operation, op_id)
        operation.params = {**operation.params, "scheduled_for": (datetime.now(UTC) - timedelta(minutes=3)).isoformat()}
        session.commit()
    executor.execute(op_id)
    result = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert result["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 0
