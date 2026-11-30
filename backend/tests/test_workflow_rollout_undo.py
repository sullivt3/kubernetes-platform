"""Pinned Deployment rollback history, reviewed writes and rollout recovery."""

import copy
import json
import uuid

import pytest
import yaml

from app.core.errors import ValidationFailedError
from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.custom_workflows import rollout, scheduling
from app.modules.custom_workflows.inputs import parse_document
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from tests.test_advanced_automation import DEPLOY, env, workflow_base  # noqa: F401
from tests.test_identity import identity  # noqa: F401

RS = "/apis/apps/v1/namespaces/default/replicasets/proof-old"
PRIVATE = "TEST_ONLY_ROLLOUT_TEMPLATE_VALUE"


def history(env):
    store = env[2]
    dep = store.objects[DEPLOY]
    dep["metadata"].setdefault("annotations", {})[rollout.REVISION] = "3"
    dep["spec"]["selector"] = {"matchLabels": {"app": "proof"}}
    dep["spec"]["template"]["metadata"]["labels"] = {"app": "proof"}
    template = copy.deepcopy(dep["spec"]["template"])
    template["metadata"]["labels"]["pod-template-hash"] = "old-hash"
    template["spec"]["containers"][0].update(image="test-only-old", env=[{"name": "PRIVATE", "value": PRIVATE}])
    store.put(
        {
            "apiVersion": "apps/v1",
            "kind": "ReplicaSet",
            "metadata": {
                "name": "proof-old",
                "namespace": "default",
                "annotations": {rollout.REVISION: "1"},
                "ownerReferences": [
                    {
                        "apiVersion": "apps/v1",
                        "kind": "Deployment",
                        "name": "proof",
                        "uid": dep["metadata"]["uid"],
                        "controller": True,
                    }
                ],
            },
            "spec": {"replicas": 0, "template": template},
            "status": {},
        }
    )
    return dep, store.objects[RS]


def definition(**changes):
    return {
        "steps": [
            {
                "id": "undo",
                "action": "resource.rollout_undo",
                "name": "proof",
                "revision": 1,
                "timeout_seconds": 1,
                **changes,
            }
        ]
    }


def create(env, document=None):
    result = env[0].post(
        workflow_base(env), json={"name": "undo-check", "document": yaml.safe_dump(document or definition())}
    )
    assert result.status_code == 201, result.text
    return workflow_base(env) + "/" + result.json()["id"]


def review(env, path):
    result = env[0].post(path + "/review")
    assert result.status_code == 200, result.text
    return result.json()


def run(env, path, reviewed):
    result = env[0].post(path + "/run", json={"review_id": reviewed["id"], "confirm": "undo-check"})
    assert result.status_code == 202, result.text
    return env[0].get("/api/v1/operations/" + result.json()["id"]).json()


@pytest.mark.parametrize(
    "changes",
    [
        {"revision": 0},
        {"revision": -1},
        {"revision": True},
        {"revision": None},
        {"revision": 1000000001},
        {"kind": "StatefulSet"},
        {"replicas": 1},
        {"revision": "${{ inputs.x + 1 }}"},
    ],
)
def test_invalid_undo_actions(changes):
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(definition(**changes)))


def test_revision_reference_is_strict_and_other_actions_cannot_consume_it():
    doc = definition(revision="${{ inputs.revision }}")
    doc["variables"] = {"revision": {"type": "integer", "default": 1, "minimum": 1}}
    assert parse_document(yaml.safe_dump(doc)).steps[0].revision == "${{ inputs.revision }}"
    doc["variables"]["revision"]["type"] = "string"
    doc["variables"]["revision"]["default"] = "1"
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(doc))
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(definition(action="resource.restart")))


def test_review_is_private_and_undo_restores_only_template_then_checks_readiness(env):
    dep, rs = history(env)
    before = copy.deepcopy(dep)
    path = create(env)
    reviewed = review(env, path)
    assert dep == before and PRIVATE not in json.dumps(reviewed)
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, uuid.UUID(reviewed["id"]))
        payload = json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))
        item = payload["steps"][0]
        assert item["undo_source"]["uid"] == rs["metadata"]["uid"] and item["hash_version"] == 3
        assert item["desired"]["spec"]["template"] == rollout.template(rs)
        assert PRIVATE.encode() not in row.ciphertext
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded", result
    output = result["steps"][0]["output"]
    assert output["accepted"] and output["ready"] and output["rolled_back_to"] == 1
    after = env[2].objects[DEPLOY]
    assert after["spec"]["replicas"] == before["spec"]["replicas"]
    assert after["spec"]["selector"] == before["spec"]["selector"]
    assert after["spec"]["template"]["spec"]["containers"][0]["image"] == "test-only-old"
    assert "pod-template-hash" not in after["spec"]["template"]["metadata"]["labels"]


@pytest.mark.parametrize(
    "case", ["missing", "current", "future", "same-template", "paused", "duplicate", "foreign", "deleting"]
)
def test_invalid_history_cannot_be_reviewed(env, case):
    dep, rs = history(env)
    if case == "missing":
        env[2].objects.pop(RS)
    if case == "current":
        rs["metadata"]["annotations"][rollout.REVISION] = "3"
    if case == "future":
        rs["metadata"]["annotations"][rollout.REVISION] = "4"
    if case == "same-template":
        rs["spec"]["template"] = copy.deepcopy(dep["spec"]["template"])
    if case == "paused":
        dep["spec"]["paused"] = True
    if case == "duplicate":
        duplicate = copy.deepcopy(rs)
        duplicate["metadata"]["name"] = "duplicate"
        duplicate["metadata"].pop("uid", None)
        env[2].put(duplicate)
    if case == "foreign":
        rs["metadata"]["ownerReferences"][0]["controller"] = False
    if case == "deleting":
        rs["metadata"]["deletionTimestamp"] = "2026-11-30T00:00:00Z"
    path = create(env)
    response = env[0].post(path + "/review")
    assert response.status_code in {409, 422}, response.text
    assert PRIVATE not in response.text


@pytest.mark.parametrize("change", ["uid", "owner", "revision", "template", "deleted"])
def test_history_drift_before_execution_is_refused(env, change):
    _dep, rs = history(env)
    path = create(env)
    reviewed = review(env, path)
    if change == "uid":
        rs["metadata"]["uid"] = str(uuid.uuid4())
    if change == "owner":
        rs["metadata"]["ownerReferences"][0]["uid"] = str(uuid.uuid4())
    if change == "revision":
        rs["metadata"]["annotations"][rollout.REVISION] = "2"
    if change == "template":
        rs["spec"]["template"]["spec"]["containers"][0]["image"] = "changed"
    if change == "deleted":
        env[2].objects.pop(RS)
    result = run(env, path, reviewed)
    assert result["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] != "test-only-old"


def test_controller_revision_changes_do_not_repeat_accepted_undo_on_retry(env, monkeypatch):
    dep, rs = history(env)
    dep["spec"]["replicas"] = 1
    dep["status"].update(replicas=1, readyReplicas=0, updatedReplicas=0, availableReplicas=0)
    path = create(env)
    reviewed = review(env, path)
    original = env[2].request
    writes = []

    def request(method, path, **kwargs):
        status, data = original(method, path, **kwargs)
        if method == "PUT" and path == DEPLOY and not (kwargs.get("params") or {}).get("dryRun") and status < 400:
            writes.append(1)
            env[2].objects[DEPLOY]["metadata"]["annotations"][rollout.REVISION] = "4"
            rs["metadata"]["annotations"][rollout.REVISION] = "4"
            data = json.dumps(env[2].objects[DEPLOY]).encode()
        return status, data

    monkeypatch.setattr(env[2], "request", request)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and len(writes) == 1
    env[2].objects[DEPLOY]["status"].update(readyReplicas=1, updatedReplicas=1, availableReplicas=1)
    response = env[0].post("/api/v1/operations/" + failed["id"] + "/retry")
    assert response.status_code == 202, response.text
    result = env[0].get("/api/v1/operations/" + failed["id"]).json()
    assert result["status"] == "succeeded" and len(writes) == 1, result


def test_branch_undo_result_supports_ready_condition_and_join(env):
    history(env)
    document = definition()
    document["steps"] += [
        {
            "id": "join",
            "action": "resource.scale",
            "name": "proof",
            "replicas": 0,
            "when": {"step": "undo", "field": "ready", "value": True},
        }
    ]
    path = create(env, document)
    result = run(env, path, review(env, path))
    assert result["status"] == "succeeded" and result["result"]["completed_steps"] == 2, result
    execution = env[0].get(path + "/history").json()[0]["execution"]
    assert execution["steps"][0]["result"] == {"status": "completed", "accepted": True, "ready": True}


def test_false_undo_branch_does_not_fetch_missing_history(env):
    document = definition()
    document["variables"] = {"undo": {"type": "boolean", "default": False}}
    document["steps"][0]["when"] = {"input": "undo", "value": True}
    path = create(env, document)
    reviewed = env[0].post(path + "/review", json={"generation": 1, "inputs": {}}).json()
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded" and result["result"]["skipped_steps"] == 1


def test_history_endpoint_does_not_return_pod_template_values(env):
    history(env)
    response = env[0].post(workflow_base(env) + "/deployment-history", json={"namespace": "default", "name": "proof"})
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store" and PRIVATE not in response.text
    assert response.json()["revisions"] == [{"revision": 1, "replicaset": "proof-old", "rollback_available": True}]


def test_schedule_binding_includes_rollback_source_identity_and_template(env):
    _dep, rs = history(env)
    path = create(env)
    reviewed = review(env, path)
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, uuid.UUID(reviewed["id"]))
        payload = json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))
        bound = scheduling.targets(payload)
        assert bound[RS] == rs["metadata"]["uid"] + ":" + rollout.template_hash(rs)
        rs["spec"]["template"]["spec"]["containers"][0]["image"] = "changed"
    fresh = review(env, path)
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, uuid.UUID(fresh["id"]))
        assert (
            scheduling.targets(json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))) != bound
        )


def test_history_list_limit_refuses_partial_inventory(env, monkeypatch):
    history(env)
    original = env[2].request

    def request(method, path, **kwargs):
        if method == "GET" and path.endswith("/replicasets"):
            return 200, json.dumps({"items": [], "metadata": {"continue": "next-page"}}).encode()
        return original(method, path, **kwargs)

    monkeypatch.setattr(env[2], "request", request)
    path = create(env)
    assert env[0].post(path + "/review").status_code == 409


def test_admission_cannot_expand_rollback_mutation(env):
    history(env)
    path = create(env)
    env[2].mutate_workload = True
    assert env[0].post(path + "/review").status_code == 409
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 0


def test_deployment_drift_after_review_is_refused(env):
    history(env)
    path = create(env)
    reviewed = review(env, path)
    env[2].objects[DEPLOY]["spec"]["replicas"] = 5
    assert run(env, path, reviewed)["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 5


def test_old_replica_termination_and_progress_failure_are_not_success(env):
    dep, _ = history(env)
    dep["spec"]["replicas"] = 1
    dep["status"].update(replicas=2, updatedReplicas=1, readyReplicas=2, availableReplicas=2)
    path = create(env)
    result = run(env, path, review(env, path))
    assert result["status"] == "failed"
    dep = env[2].objects[DEPLOY]
    dep["status"].update(
        replicas=1, conditions=[{"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}]
    )
    retry = env[0].post("/api/v1/operations/" + result["id"] + "/retry")
    assert retry.status_code == 202
    assert env[0].get("/api/v1/operations/" + result["id"]).json()["status"] == "failed"


def test_cancellation_after_acceptance_retains_write_and_retry_does_not_undo_twice(env, monkeypatch):
    from datetime import UTC, datetime

    from app.orchestration.models import Operation, OperationStatus

    history(env)
    path = create(env)
    reviewed = review(env, path)
    from app.modules.custom_workflows import service as workflows

    original = workflows.apply_mutation
    accepted = []

    def apply(api, item, reauthorize):
        result = original(api, item, reauthorize)
        if not accepted:
            accepted.append(1)
            with get_session_factory()() as session:
                from sqlalchemy import select

                operation = session.scalar(
                    select(Operation).where(Operation.params["review_id"].as_string() == reviewed["id"])
                )
                operation.status = OperationStatus.CANCELLING
                operation.cancel_requested_at = datetime.now(UTC)
                session.commit()
        return result

    monkeypatch.setattr(workflows, "apply_mutation", apply)
    result = run(env, path, reviewed)
    assert result["status"] == "cancelled"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == "test-only-old"
    env[2].objects[RS]["metadata"]["annotations"][rollout.REVISION] = "4"
    assert env[0].post("/api/v1/operations/" + result["id"] + "/retry").status_code == 202
    assert env[0].get("/api/v1/operations/" + result["id"]).json()["status"] == "succeeded"


def test_scheduled_rollback_refuses_history_replacement_with_same_deployment(env, executor):
    from tests.conftest import RecordingDispatcher
    from tests.test_workflow_scheduling import fire

    _, rs = history(env)
    path = create(env)
    reviewed = review(env, path)
    response = env[0].post(
        path + "/schedule",
        json={
            "review_id": reviewed["id"],
            "revision": 0,
            "rule": {"timezone": "UTC", "time": "09:00"},
            "confirm": "undo-check",
            "acknowledge_recurring_mutations": True,
        },
    )
    assert response.status_code == 200, response.text
    rs["metadata"]["uid"] = str(uuid.uuid4())
    _, op_id = fire(response.json(), RecordingDispatcher())
    executor.execute(op_id)
    assert env[0].get("/api/v1/operations/" + str(op_id)).json()["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] != "test-only-old"


def test_history_and_queued_rollbacks_observe_current_roles(identity, monkeypatch, executor, recording_dispatcher):
    from app.api import deps
    from app.modules.kubernetes import client as kc
    from tests.fake_kube import kubeconfig_text
    from tests.test_advanced_automation import AutomationStore

    store = AutomationStore()
    kc.set_client_factory(store.factory)
    try:
        client, headers = identity.client, identity.bearer()
        identity.role("org-admin")
        imported = client.post(
            "/api/v1/clusters/import", headers=headers, json={"name": "undo-roles", "kubeconfig": kubeconfig_text()}
        )
        base = "/api/v1/clusters/" + imported.json()["cluster_id"] + "/custom-workflows"
        created = client.post(
            base, headers=headers, json={"name": "undo-check", "document": yaml.safe_dump(definition())}
        )
        path = base + "/" + created.json()["id"]
        history((client, imported.json()["cluster_id"], store))
        identity.role("viewer")
        assert (
            client.post(
                base + "/deployment-history", headers=headers, json={"namespace": "default", "name": "proof"}
            ).status_code
            == 403
        )
        identity.role("operator")
        response = client.post(
            base + "/deployment-history", headers=headers, json={"namespace": "default", "name": "proof"}
        )
        assert response.status_code == 200 and PRIVATE not in response.text
        reviewed = client.post(path + "/review", headers=headers).json()
        monkeypatch.setattr(deps, "get_dispatcher", lambda: recording_dispatcher)
        queued = client.post(
            path + "/run", headers=headers, json={"review_id": reviewed["id"], "confirm": "undo-check"}
        )
        assert queued.status_code == 202
        identity.role("viewer")
        executor.execute(uuid.UUID(queued.json()["id"]))
        result = client.get("/api/v1/operations/" + queued.json()["id"], headers=headers).json()
        assert result["status"] == "failed"
        assert store.objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] != "test-only-old"
    finally:
        kc.set_client_factory(None)


def test_old_failure_condition_waits_for_new_generation_observation(env, monkeypatch):
    dep, _ = history(env)
    dep["metadata"]["generation"] = 10
    path = create(env)
    reviewed = review(env, path)
    # The controller has not observed the accepted generation yet.
    dep["status"].update(
        observedGeneration=9,
        conditions=[{"type": "Progressing", "status": "False", "reason": "ProgressDeadlineExceeded"}],
    )
    original = env[2].request
    seen = []

    def request(method, path, **kwargs):
        if (
            method == "GET"
            and path == DEPLOY
            and env[2].objects[DEPLOY]["metadata"].get("annotations", {}).get(workflows.MARKER)
        ):
            seen.append(1)
            if len(seen) >= 1:
                env[2].objects[DEPLOY]["status"].update(
                    observedGeneration=env[2].objects[DEPLOY]["metadata"]["generation"], conditions=[]
                )
        return original(method, path, **kwargs)

    from app.modules.custom_workflows import service as workflows

    monkeypatch.setattr(env[2], "request", request)
    assert run(env, path, reviewed)["status"] == "succeeded"
    assert len(seen) >= 1
