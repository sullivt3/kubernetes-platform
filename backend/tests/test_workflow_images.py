"""Single-container image updates through reviewed plans and the real executor."""

import copy
import json
import uuid

import pytest
import yaml

from app.core.errors import ValidationFailedError
from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.custom_workflows.images import valid_reference
from app.modules.custom_workflows.inputs import parse_document
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from tests.test_advanced_automation import DEPLOY, env, workflow_base  # noqa: F401
from tests.test_identity import identity  # noqa: F401

OLD = "example.invalid/app:v1"
NEW = "example.invalid/app:v2"
PRIVATE = "TEST_ONLY_CONTAINER_ENV_VALUE"
DIGEST = "example.invalid/app@sha256:" + "a" * 64


def deployment(env):
    dep = env[2].objects[DEPLOY]
    dep["spec"]["selector"] = {"matchLabels": {"app": "proof"}}
    dep["spec"]["template"]["spec"].update(
        containers=[
            {
                "name": "api",
                "image": OLD,
                "imagePullPolicy": "IfNotPresent",
                "env": [{"name": "PRIVATE", "value": PRIVATE}],
            },
            {"name": "sidecar", "image": "example.invalid/side:v1", "args": ["stay-unchanged"]},
        ],
        initContainers=[{"name": "init-only", "image": "example.invalid/init:v1"}],
    )
    return dep


def document(**changes):
    return {
        "steps": [
            {
                "id": "update",
                "action": "resource.set_image",
                "kind": "Deployment",
                "name": "proof",
                "container": "api",
                "image": NEW,
                "timeout_seconds": 1,
                **changes,
            }
        ]
    }


def create(env, doc=None):
    response = env[0].post(
        workflow_base(env), json={"name": "image-check", "document": yaml.safe_dump(doc or document())}
    )
    assert response.status_code == 201, response.text
    return workflow_base(env) + "/" + response.json()["id"]


def review(env, path, body=None):
    response = env[0].post(path + "/review", json=body) if body else env[0].post(path + "/review")
    assert response.status_code == 200, response.text
    return response.json()


def run(env, path, reviewed):
    response = env[0].post(path + "/run", json={"review_id": reviewed["id"], "confirm": "image-check"})
    assert response.status_code == 202, response.text
    return env[0].get("/api/v1/operations/" + response.json()["id"]).json()


@pytest.mark.parametrize(
    "value",
    [
        "busybox:1.37.0",
        "docker.io/library/busybox:1.37.0",
        DIGEST,
        "localhost:5000/team/app:Build_1",
        "registry.EXAMPLE.com:443/org/app:release-1.2",
        "[2001:db8::1]:5000/app:v1",
        "app:v1@sha256:" + "b" * 64,
        "team/app__name:1",
        "team/app--name:1",
    ],
)
def test_explicit_image_references(value):
    assert valid_reference(value)
    assert parse_document(yaml.safe_dump(document(image=value)))


@pytest.mark.parametrize(
    "value",
    [
        "busybox",
        "example.invalid/app",
        "app:",
        "app:bad tag",
        "https://registry/app:1",
        "user:password@registry/app:1",
        "app@sha256:short",
        "app@sha256:" + "A" * 64,
        "app@sha512:" + "a" * 128,
        "app:1\n",
        "app:$(id)",
        "app:${HOME}",
        "app:1;curl",
        "Repo/app:1",
        "repo//app:1",
        "../app:1",
        "registry:0/app:1",
        "registry:65536/app:1",
        "registry:abc/app:1",
        "[not-ip]/app:1",
        "[fe80::1%eth0]/app:1",
        "app:" + ("x" * 129),
        "app:" + ("x" * 250),
        True,
        None,
        1,
    ],
)
def test_invalid_image_references(value):
    assert not valid_reference(value)
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(document(image=value)))


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "StatefulSet"},
        {"container": "*"},
        {"container": None},
        {"container": "api.other"},
        {"replicas": 2},
        {"revision": 1},
        {"action": "resource.restart"},
    ],
)
def test_image_action_parameters_are_narrow(changes):
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(document(**changes)))


def test_review_before_after_is_safe_and_only_selected_image_changes(env):
    dep = deployment(env)
    before = copy.deepcopy(dep)
    path = create(env)
    reviewed = review(env, path)
    assert dep == before and PRIVATE not in json.dumps(reviewed)
    assert reviewed["steps"][0]["image_changes"] == [{"container": "api", "before_image": OLD, "after_image": NEW}]
    with get_session_factory()() as session:
        row = session.get(CustomResourceReview, uuid.UUID(reviewed["id"]))
        assert PRIVATE.encode() not in row.ciphertext
        payload = json.loads(get_secret_store().unseal(SealedSecret(row.key_id, row.ciphertext)))
        expected = copy.deepcopy(before["spec"])
        expected["template"]["spec"]["containers"][0]["image"] = NEW
        assert payload["steps"][0]["desired"]["spec"] == expected
    result = run(env, path, reviewed)
    assert result["status"] == "succeeded", result
    assert result["steps"][0]["output"]["ready"] and result["steps"][0]["output"]["image"] == NEW
    assert env[2].objects[DEPLOY]["spec"] == expected


@pytest.mark.parametrize("case", ["missing", "init", "duplicate", "paused"])
def test_invalid_target_container_cannot_be_reviewed(env, case):
    dep = deployment(env)
    if case == "missing":
        dep["spec"]["template"]["spec"]["containers"][0]["name"] = "other"
    if case == "init":
        dep["spec"]["template"]["spec"]["containers"][0]["name"] = "other"
    if case == "duplicate":
        dep["spec"]["template"]["spec"]["containers"][1]["name"] = "api"
    if case == "paused":
        dep["spec"]["paused"] = True
    path = create(env, document(container="init-only") if case == "init" else None)
    response = env[0].post(path + "/review")
    assert response.status_code in {409, 422}, response.text
    assert PRIVATE not in response.text


def test_image_variables_are_frozen_and_validated_after_resolution(env):
    deployment(env)
    doc = document(image="${{ inputs.image }}", container="${{ inputs.container }}")
    doc["variables"] = {
        "image": {"type": "string", "required": True},
        "container": {"type": "string", "default": "api"},
    }
    path = create(env, doc)
    invalid = env[0].post(path + "/review", json={"generation": 1, "inputs": {"image": "not-an-explicit-image"}})
    assert invalid.status_code == 422
    reviewed = review(env, path, {"generation": 1, "inputs": {"image": DIGEST}})
    assert run(env, path, reviewed)["status"] == "succeeded"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == DIGEST


def test_deployment_uid_or_content_drift_blocks_the_write(env):
    deployment(env)
    path = create(env)
    reviewed = review(env, path)
    env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][1]["image"] = "example.invalid/side:changed"
    assert run(env, path, reviewed)["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == OLD
    reviewed = review(env, path)
    env[2].objects[DEPLOY]["metadata"]["uid"] = str(uuid.uuid4())
    assert run(env, path, reviewed)["status"] == "failed"


def test_admission_cannot_change_fields_outside_the_image(env):
    deployment(env)
    path = create(env)
    env[2].mutate_workload = True
    assert env[0].post(path + "/review").status_code == 409
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == OLD


def test_accepted_image_update_retry_waits_without_repeating_write(env, monkeypatch):
    from app.modules.custom_workflows import rollout

    dep = deployment(env)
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
            env[2].objects[DEPLOY]["metadata"]["annotations"][rollout.REVISION] = "2"
            data = json.dumps(env[2].objects[DEPLOY]).encode()
        return status, data

    monkeypatch.setattr(env[2], "request", request)
    failed = run(env, path, reviewed)
    assert failed["status"] == "failed" and len(writes) == 1
    env[2].objects[DEPLOY]["status"].update(readyReplicas=1, updatedReplicas=1, availableReplicas=1)
    assert env[0].post("/api/v1/operations/" + failed["id"] + "/retry").status_code == 202
    result = env[0].get("/api/v1/operations/" + failed["id"]).json()
    assert result["status"] == "succeeded" and len(writes) == 1


def test_branch_join_reviews_each_possible_before_image(env):
    deployment(env)
    doc = {
        "steps": [
            {"id": "health", "action": "cluster.check"},
            {
                **document()["steps"][0],
                "id": "first",
                "when": {"step": "health", "field": "ready_nodes", "operator": "gte", "value": 2},
            },
            {**document(image="example.invalid/app:v3")["steps"][0], "id": "join"},
        ]
    }
    path = create(env, doc)
    reviewed = review(env, path)
    changes = reviewed["steps"][-1]["image_changes"]
    assert {v["before_image"] for v in changes} == {OLD, NEW}
    assert run(env, path, reviewed)["status"] == "succeeded"
    output = env[0].get(path + "/history").json()[0]["execution"]["steps"][-1]["result"]
    assert output == {"status": "completed", "accepted": True, "ready": True}


def test_false_image_branch_skips_nonexistent_target(env):
    doc = document(name="not-created")
    doc["variables"] = {"update": {"type": "boolean", "default": False}}
    doc["steps"][0]["when"] = {"input": "update", "value": True}
    path = create(env, doc)
    reviewed = review(env, path, {"generation": 1, "inputs": {}})
    assert reviewed["steps"][0].get("image_changes") is None
    assert run(env, path, reviewed)["result"]["skipped_steps"] == 1


def test_safe_container_lookup_excludes_init_and_private_fields(env):
    deployment(env)
    response = env[0].post(
        workflow_base(env) + "/deployment-containers", json={"namespace": "default", "name": "proof"}
    )
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.json()["containers"] == [
        {"name": "api", "current_image": OLD},
        {"name": "sidecar", "current_image": "example.invalid/side:v1"},
    ]
    assert PRIVATE not in response.text and "init-only" not in response.text


def test_schedule_freezes_the_reviewed_container_and_image(env):
    from tests.test_workflow_scheduling import fire

    deployment(env)
    path = create(env)
    reviewed = review(env, path)
    approved = env[0].post(
        path + "/schedule",
        json={
            "review_id": reviewed["id"],
            "revision": 0,
            "rule": {"timezone": "UTC", "time": "09:00"},
            "confirm": "image-check",
            "acknowledge_recurring_mutations": True,
        },
    )
    assert approved.status_code == 200, approved.text
    _, op_id = fire(approved.json())
    result = env[0].get("/api/v1/operations/" + str(op_id)).json()
    assert result["status"] == "succeeded", result
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == NEW
    template = copy.deepcopy(env[2].objects[DEPLOY]["spec"]["template"])
    _, second_id = fire(approved.json())
    assert env[0].get("/api/v1/operations/" + str(second_id)).json()["status"] == "succeeded"
    assert env[2].objects[DEPLOY]["spec"]["template"] == template


def test_image_lookup_and_queued_operation_recheck_roles(identity, monkeypatch, executor, recording_dispatcher):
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
            "/api/v1/clusters/import", headers=headers, json={"name": "image-roles", "kubeconfig": kubeconfig_text()}
        )
        base = "/api/v1/clusters/" + imported.json()["cluster_id"] + "/custom-workflows"
        created = client.post(
            base, headers=headers, json={"name": "image-check", "document": yaml.safe_dump(document())}
        )
        path = base + "/" + created.json()["id"]
        deployment((client, imported.json()["cluster_id"], store))
        identity.role("viewer")
        assert (
            client.post(
                base + "/deployment-containers", headers=headers, json={"namespace": "default", "name": "proof"}
            ).status_code
            == 403
        )
        identity.role("operator")
        assert (
            client.post(
                base + "/deployment-containers", headers=headers, json={"namespace": "default", "name": "proof"}
            ).status_code
            == 200
        )
        reviewed = client.post(path + "/review", headers=headers).json()
        monkeypatch.setattr(deps, "get_dispatcher", lambda: recording_dispatcher)
        queued = client.post(
            path + "/run", headers=headers, json={"review_id": reviewed["id"], "confirm": "image-check"}
        )
        assert queued.status_code == 202
        identity.role("viewer")
        executor.execute(uuid.UUID(queued.json()["id"]))
        result = client.get("/api/v1/operations/" + queued.json()["id"], headers=headers).json()
        assert (
            result["status"] == "failed"
            and store.objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == OLD
        )
    finally:
        kc.set_client_factory(None)


def test_matching_image_checks_readiness_without_changing_pod_template(env):
    dep = deployment(env)
    before = copy.deepcopy(dep["spec"]["template"])
    path = create(env, document(image=OLD))
    reviewed = review(env, path)
    assert reviewed["steps"][0]["image_changes"][0]["before_image"] == OLD
    assert run(env, path, reviewed)["status"] == "succeeded"
    assert env[2].objects[DEPLOY]["spec"]["template"] == before


def test_image_update_cancellation_retains_accepted_image_and_can_resume(env, monkeypatch):
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.modules.custom_workflows import service as workflows
    from app.orchestration.models import Operation, OperationStatus

    deployment(env)
    path = create(env)
    reviewed = review(env, path)
    original = workflows.apply_mutation
    once = []

    def apply(api, item, reauthorize):
        live = original(api, item, reauthorize)
        if not once:
            once.append(1)
            with get_session_factory()() as session:
                operation = session.scalar(
                    select(Operation).where(Operation.params["review_id"].as_string() == reviewed["id"])
                )
                operation.status = OperationStatus.CANCELLING
                operation.cancel_requested_at = datetime.now(UTC)
                session.commit()
        return live

    monkeypatch.setattr(workflows, "apply_mutation", apply)
    cancelled = run(env, path, reviewed)
    assert cancelled["status"] == "cancelled"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == NEW
    assert env[0].post("/api/v1/operations/" + cancelled["id"] + "/retry").status_code == 202
    assert env[0].get("/api/v1/operations/" + cancelled["id"]).json()["status"] == "succeeded"


def test_image_wait_rejects_other_container_edit_after_acceptance(env, monkeypatch):
    from app.modules.custom_workflows import service as workflows

    deployment(env)
    path = create(env)
    reviewed = review(env, path)
    original = workflows.apply_mutation

    def apply(api, item, reauthorize):
        result = original(api, item, reauthorize)
        result["spec"]["template"]["spec"]["containers"][1]["image"] = "example.invalid/side:external"
        return result

    monkeypatch.setattr(workflows, "apply_mutation", apply)
    assert run(env, path, reviewed)["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["template"]["spec"]["containers"][0]["image"] == NEW
