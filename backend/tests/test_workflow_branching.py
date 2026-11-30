"""Conditional plans, real executor skips, branch-aware joins and recovery guards."""

import copy
import json
import uuid

import pytest
import yaml

from app.core.errors import ValidationFailedError
from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.custom_workflows import branching
from app.modules.custom_workflows import service as workflows
from app.modules.custom_workflows.inputs import parse_document
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from tests.test_advanced_automation import DEPLOY, env, workflow_base  # noqa: F401


def doc():
    return {
        "variables": {"deploy": {"type": "boolean", "default": True}},
        "steps": [
            {"id": "health", "action": "cluster.check"},
            {
                "id": "large",
                "action": "resource.scale",
                "name": "proof",
                "replicas": 2,
                "when": {
                    "all": [
                        {"input": "deploy", "value": True},
                        {"step": "health", "field": "ready_nodes", "operator": "gte", "value": 2},
                    ]
                },
            },
            {
                "id": "small",
                "action": "resource.scale",
                "name": "proof",
                "replicas": 1,
                "when": {"step": "large", "field": "status", "value": "skipped"},
            },
            {"id": "join", "action": "resource.scale", "name": "proof", "replicas": 3},
            {"id": "ready", "action": "resource.wait", "name": "proof", "timeout_seconds": 1},
        ],
    }


def create(env, definition=None):
    response = env[0].post(
        workflow_base(env), json={"name": "branch-check", "document": yaml.safe_dump(definition or doc())}
    )
    assert response.status_code == 201, response.text
    return workflow_base(env) + "/" + response.json()["id"]


def review(env, path, inputs=None):
    response = env[0].post(path + "/review", json={"generation": 1, "inputs": inputs or {}})
    assert response.status_code == 200, response.text
    return response.json()


def run(env, path, reviewed):
    response = env[0].post(path + "/run", json={"review_id": reviewed["id"], "confirm": "branch-check"})
    assert response.status_code == 202, response.text
    return env[0].get("/api/v1/operations/" + response.json()["id"]).json()


@pytest.mark.parametrize("two_nodes", [False, True])
def test_runtime_paths_review_both_alternatives_and_join_same_target(env, two_nodes):
    path = create(env)
    original = copy.deepcopy(env[2].objects[DEPLOY])
    reviewed = review(env, path)
    assert reviewed["branching"] and reviewed["possible_paths"] == 2
    assert reviewed["steps"][1]["branch_preview"] == "runtime"
    assert env[2].objects[DEPLOY] == original
    with get_session_factory()() as session:
        saved = session.get(CustomResourceReview, uuid.UUID(reviewed["id"]))
        payload = json.loads(get_secret_store().unseal(SealedSecret(saved.key_id, saved.ciphertext)))
        assert payload["branch_plan"] == 2 and len(payload["steps"][3]["variants"]) == 2
        assert b'"variants"' not in saved.ciphertext
    if two_nodes:
        env[2].put(
            {
                "apiVersion": "v1",
                "kind": "Node",
                "metadata": {"name": "node2"},
                "status": {"conditions": [{"type": "Ready", "status": "True"}]},
            }
        )
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded", result
    assert result["result"] == {"completed_steps": 4, "skipped_steps": 1, "total_steps": 5, "status": "Completed"}
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 3
    assert result["steps"][2 if two_nodes else 1]["status"] == "skipped"
    history = env[0].get(path + "/history").json()[0]
    assert history["execution"]["operation_status"] == "succeeded"
    assert history["execution"]["steps"][1]["decision"] is two_nodes
    assert "inputs" not in history["execution"]


def test_false_input_folds_paths_and_never_reads_missing_target(env):
    definition = {
        "variables": {"enabled": {"type": "boolean", "default": False}},
        "steps": [
            {"action": "cluster.check"},
            {
                "id": "never",
                "action": "resource.wait",
                "name": "does-not-exist",
                "when": {"input": "enabled", "value": True},
            },
        ],
    }
    path = create(env, definition)
    reviewed = review(env, path)
    assert reviewed["possible_paths"] == 1 and reviewed["steps"][1]["branch_preview"] == "will_skip"
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded" and result["steps"][-1]["status"] == "skipped"
    assert result["result"]["skipped_steps"] == 1
    assert not any(p.endswith("/does-not-exist") for _, p, _ in env[2].requests)


def test_skipped_output_is_missing_even_for_ne_and_explicit_status_can_join(env):
    definition = {
        "variables": {"enabled": {"type": "boolean", "default": False}},
        "steps": [
            {
                "id": "first",
                "action": "resource.scale",
                "name": "absent",
                "replicas": 1,
                "when": {"input": "enabled", "value": True},
            },
            {
                "id": "missing",
                "action": "resource.scale",
                "name": "absent",
                "replicas": 2,
                "when": {"step": "first", "field": "accepted", "operator": "ne", "value": True},
            },
            {
                "action": "cluster.check",
                "when": {
                    "any": [
                        {"step": "first", "field": "status", "value": "skipped"},
                        {"step": "missing", "field": "accepted", "value": True},
                    ]
                },
            },
        ],
    }
    path = create(env, definition)
    result = run(env, path, review(env, path))
    assert result["status"] == "succeeded" and result["result"]["skipped_steps"] == 2
    assert not any(p.endswith("/absent") for _, p, _ in env[2].requests)


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["steps"][1].update(id="health"),
        lambda d: d["steps"][0].update(when={"step": "large", "field": "status", "value": "completed"}),
        lambda d: d["steps"][1].update(when={"step": "large", "field": "accepted", "value": True}),
        lambda d: d["steps"][1].update(when={"step": "missing", "field": "accepted", "value": True}),
        lambda d: d["steps"][1].update(when={"step": "health", "field": "accepted", "value": True}),
        lambda d: d["steps"][1].update(when={"step": "health", "field": "ready_nodes", "value": True}),
        lambda d: d["steps"][1].update(when={"input": "deploy", "operator": "gt", "value": True}),
        lambda d: d["steps"][1].update(when={"input": "unknown", "value": True}),
        lambda d: d["steps"][1].update(when={"input": "deploy", "step": "health", "field": "ready_nodes", "value": 2}),
        lambda d: d["steps"][1].update(when={"step": "health", "field": "status", "value": "failed"}),
        lambda d: d["steps"][1].update(when={"all": [{"all": [{"input": "deploy", "value": True}]}]}),
        lambda d: d["steps"][1].update(when={"expression": "__import__('os').system('unsafe')"}),
        lambda d: d["steps"][1].update(when={"all": [{"input": "deploy", "value": True}] * 9}),
    ],
)
def test_invalid_conditions_cycles_fields_and_expressions_are_refused(edit):
    definition = doc()
    edit(definition)
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(definition))


def test_branch_complexity_budget_stops_review_without_writes(env):
    definition = {
        "steps": [{"id": "health-" + str(i), "action": "cluster.check"} for i in range(6)]
        + [
            {
                "id": "branch-" + str(i),
                "action": "cluster.check",
                "when": {"step": "health-" + str(i), "field": "ready_nodes", "operator": "gte", "value": 2},
            }
            for i in range(6)
        ]
    }
    path = create(env, definition)
    response = env[0].post(path + "/review")
    assert response.status_code == 422 and "32" in response.text
    assert not any(
        method in {"PUT", "PATCH", "POST", "DELETE"} and not params.get("dryRun")
        for method, _, params in env[2].requests
    )


def test_plan_size_and_dry_run_budgets_are_enforced(env, monkeypatch):
    path = create(env)
    monkeypatch.setattr(branching, "MAX_PLAN_BYTES", 1)
    assert env[0].post(path + "/review", json={"generation": 1}).status_code == 422
    monkeypatch.setattr(branching, "MAX_PLAN_BYTES", 4 * 1024 * 1024)
    monkeypatch.setattr(branching, "MAX_DRY_RUNS", 0)
    assert env[0].post(path + "/review", json={"generation": 1}).status_code == 422


def observe_writes(store, monkeypatch):
    accepted = []
    original = store.request

    def request(method, path, *, params=None, **kwargs):
        if method == "PUT" and path == DEPLOY and not (params or {}).get("dryRun"):
            accepted.append(path)
        return original(method, path, params=params, **kwargs)

    monkeypatch.setattr(store, "request", request)
    return accepted


def test_retry_uses_persisted_decisions_and_preserves_skipped_checkpoints(env, monkeypatch):
    writes = observe_writes(env[2], monkeypatch)
    path = create(env)
    env[2].objects[DEPLOY]["status"]["readyReplicas"] = 0
    reviewed = review(env, path)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and failed["steps"][1]["status"] == "skipped"
    env[2].objects[DEPLOY]["status"]["readyReplicas"] = 3
    accepted_count = len(writes)
    assert accepted_count == 2

    def forbidden(*args):
        raise AssertionError("A decided branch must not be evaluated again")

    monkeypatch.setattr(branching, "possibilities", forbidden)
    response = env[0].post("/api/v1/operations/" + failed["id"] + "/retry")
    assert response.status_code == 202
    final = env[0].get("/api/v1/operations/" + failed["id"]).json()
    assert final["status"] == "succeeded", final
    assert final["steps"][1]["status"] == "skipped" and final["steps"][1]["attempts"] == 1
    assert len(writes) == accepted_count


@pytest.mark.parametrize("after_completion", [False, True])
def test_recovery_after_acceptance_never_repeats_action_or_branch_decision(env, monkeypatch, after_completion):
    definition = {
        "variables": {"enabled": {"type": "boolean", "default": True}},
        "steps": [
            {
                "id": "scale",
                "action": "resource.scale",
                "name": "proof",
                "replicas": 2,
                "when": {"input": "enabled", "value": True},
            }
        ],
    }
    writes = observe_writes(env[2], monkeypatch)
    path = create(env, definition)
    reviewed = review(env, path)
    original_action, original_record = workflows.perform_step, branching._record
    once = {"fail": True}
    if not after_completion:

        def perform(*args):
            result = original_action(*args)
            if once["fail"]:
                once["fail"] = False
                raise RuntimeError("Interrupted after Kubernetes accepted the write")
            return result

        monkeypatch.setattr(workflows, "perform_step", perform)
    else:

        def record(*args, **kwargs):
            result = original_record(*args, **kwargs)
            if len(args) == 4 and once["fail"]:
                once["fail"] = False
                raise RuntimeError("Interrupted after the journal committed")
            return result

        monkeypatch.setattr(branching, "_record", record)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and env[2].objects[DEPLOY]["spec"]["replicas"] == 2

    def forbidden(*args):
        raise AssertionError("Persisted decisions must survive recovery")

    monkeypatch.setattr(branching, "possibilities", forbidden)
    retried = env[0].post("/api/v1/operations/" + failed["id"] + "/retry")
    assert retried.status_code == 202
    assert env[0].get("/api/v1/operations/" + failed["id"]).json()["status"] == "succeeded"
    assert len(writes) == 1


def test_finished_branch_counts_recover_after_last_checkpoint_before_finish(env, executor):
    from app.orchestration.models import Operation, OperationStatus

    path = create(env)
    result = run(env, path, review(env, path))
    assert result["status"] == "succeeded"
    with get_session_factory()() as session:
        operation = session.get(Operation, uuid.UUID(result["id"]))
        operation.status = OperationStatus.QUEUED
        operation.result = None
        operation.finished_at = None
        operation.worker_id = None
        session.commit()
    executor.execute(uuid.UUID(result["id"]))
    recovered = env[0].get("/api/v1/operations/" + result["id"]).json()
    assert recovered["status"] == "succeeded"
    assert recovered["result"] == {"completed_steps": 4, "skipped_steps": 1, "total_steps": 5, "status": "Completed"}


def test_generic_executor_preserves_skip_outputs_on_retry(inline_service, principal):
    from pydantic import BaseModel

    from app.orchestration.models import OperationStatus
    from app.orchestration.workflow import (
        StepDefinition,
        StepFailedError,
        StepSkipped,
        WorkflowDefinition,
        workflow_registry,
    )

    class Params(BaseModel):
        pass

    calls = {"skip": 0, "fail": 0}

    def skip(ctx):
        calls["skip"] += 1
        raise StepSkipped()

    def fail(ctx):
        calls["fail"] += 1
        if calls["fail"] == 1:
            raise StepFailedError("Deliberate interruption")
        assert ctx.outputs["skip"]["status"] == "skipped"
        ctx.set_result({"saw_skip": True})

    kind = "test.workflow.branch-skips"
    workflow_registry.register(
        WorkflowDefinition(
            type=kind,
            title="Skip recovery",
            description="Test only",
            params_model=Params,
            plan=lambda p: [StepDefinition("skip", "Skip", skip), StepDefinition("fail", "Resume", fail)],
        )
    )
    try:
        operation = inline_service.submit(principal, kind, {})
        assert operation.status == OperationStatus.FAILED
        retried = inline_service.retry(principal, operation.id)
        assert retried.status == OperationStatus.SUCCEEDED and retried.result["saw_skip"]
        assert calls["skip"] == 1
    finally:
        workflow_registry.unregister(kind)


def test_edited_definition_and_target_drift_stop_a_branch(env):
    path = create(env)
    reviewed = review(env, path)
    env[2].objects[DEPLOY]["spec"]["replicas"] = 5
    result = run(env, path, reviewed)
    assert result["status"] == "failed" and env[2].objects[DEPLOY]["spec"]["replicas"] == 5
    reviewed = review(env, path)
    assert (
        env[0].put(path, json={"name": "branch-check", "generation": 1, "document": yaml.safe_dump(doc())}).status_code
        == 200
    )
    assert run(env, path, reviewed)["status"] == "failed"


def test_cancellation_stops_before_branch_mutation_and_retry_is_safe(env, monkeypatch):
    from datetime import UTC, datetime

    from app.orchestration.models import Operation, OperationStatus

    path = create(env)
    reviewed = review(env, path)
    original = workflows.perform_step
    once = {"cancel": True}

    def action(ctx, api, payload, spec, item, step):
        result = original(ctx, api, payload, spec, item, step)
        if step.action == "cluster.check" and once["cancel"]:
            once["cancel"] = False
            with get_session_factory()() as session:
                operation = session.get(Operation, ctx.operation_id)
                operation.cancel_requested_at = datetime.now(UTC)
                operation.status = OperationStatus.CANCELLING
                session.commit()
        return result

    monkeypatch.setattr(workflows, "perform_step", action)
    cancelled = run(env, path, reviewed)
    assert cancelled["status"] == "cancelled" and env[2].objects[DEPLOY]["spec"]["replicas"] == 0
    retried = env[0].post("/api/v1/operations/" + cancelled["id"] + "/retry")
    assert retried.status_code == 202
    assert env[0].get("/api/v1/operations/" + cancelled["id"]).json()["status"] == "succeeded"


def test_repeated_and_complementary_results_keep_only_feasible_paths(env):
    definition = {
        "steps": [{"id": "health", "action": "cluster.check"}]
        + [
            {
                "id": "branch-" + str(i),
                "action": "cluster.check",
                "when": {
                    "step": "health",
                    "field": "ready_nodes",
                    "operator": "gte" if i % 2 == 0 else "lt",
                    "value": 2,
                },
            }
            for i in range(10)
        ]
    }
    path = create(env, definition)
    reviewed = review(env, path)
    assert reviewed["possible_paths"] == 2
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded" and result["result"]["skipped_steps"] == 5


def test_compound_conditions_preserve_correlations_through_a_join(env):
    definition = {
        "steps": [
            {"id": "one", "action": "cluster.check"},
            {"id": "two", "action": "cluster.check"},
            {
                "id": "both",
                "action": "cluster.check",
                "when": {
                    "all": [
                        {"step": "one", "field": "ready_nodes", "operator": "gte", "value": 2},
                        {"step": "two", "field": "ready_nodes", "operator": "gte", "value": 2},
                    ]
                },
            },
            {
                "id": "complement",
                "action": "cluster.check",
                "when": {
                    "any": [
                        {"step": "one", "field": "ready_nodes", "operator": "lt", "value": 2},
                        {"step": "two", "field": "ready_nodes", "operator": "lt", "value": 2},
                    ]
                },
            },
        ]
    }
    path = create(env, definition)
    reviewed = review(env, path)
    assert reviewed["possible_paths"] == 2
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded" and result["steps"][2]["status"] == "skipped"
