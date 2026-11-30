"""Typed input boundaries and immutable, encrypted workflow execution plans."""

import copy
import json
import uuid

import pytest
import yaml
from sqlalchemy import select

from app.core.errors import ValidationFailedError
from app.core.secrets import SealedSecret, get_secret_store
from app.db.session import get_session_factory
from app.modules.custom_workflows.inputs import Document, ReviewInput, parse_document, resolve
from app.modules.custom_workflows.models import CustomWorkflow
from app.modules.kubernetes.custom_resource_models import CustomResourceReview
from app.orchestration.models import OperationLog
from tests.test_advanced_automation import DEPLOY, env, workflow_base  # noqa: F401
from tests.test_identity import identity  # noqa: F401


def definition():
    return {
        "variables": {
            "namespace": {"type": "string", "default": "default", "enum": ["default", "other"]},
            "target": {"type": "string", "required": True, "min_length": 1, "max_length": 63},
            "replicas": {"type": "integer", "default": 2, "minimum": 0, "maximum": 5},
            "timeout": {"type": "integer", "default": 5, "minimum": 1, "maximum": 600},
        },
        "steps": [
            {
                "action": "resource.scale",
                "name": "${{ inputs.target }}",
                "namespace": "${{ inputs.namespace }}",
                "replicas": "${{ inputs.replicas }}",
            },
            {
                "action": "resource.wait",
                "name": "${{ inputs.target }}",
                "namespace": "${{ inputs.namespace }}",
                "timeout_seconds": "${{ inputs.timeout }}",
            },
        ],
    }


def create(env, doc=None):
    response = env[0].post(
        workflow_base(env), json={"name": "typed-workflow", "document": yaml.safe_dump(doc or definition())}
    )
    assert response.status_code == 201, response.text
    return workflow_base(env) + "/" + response.json()["id"], response.json()


def test_schema_defaults_frozen_review_and_real_executor(env):
    client, _, store = env
    path, row = create(env)
    original = copy.deepcopy(store.objects[DEPLOY])
    schema = client.post(path + "/inputs")
    assert schema.status_code == 200 and schema.headers["cache-control"] == "no-store"
    assert schema.json()["variables"]["target"]["required"]
    assert not schema.json()["variables"]["replicas"]["required"]
    values = {"target": "proof"}
    reviewed = client.post(path + "/review", json={"generation": 1, "inputs": values})
    assert reviewed.status_code == 200, reviewed.text
    assert store.objects[DEPLOY] == original
    assert reviewed.json()["steps"][0]["replicas"] == 2
    assert "inputs" not in reviewed.json()
    with get_session_factory()() as session:
        saved = session.get(CustomResourceReview, uuid.UUID(reviewed.json()["id"]))
        payload = json.loads(get_secret_store().unseal(SealedSecret(saved.key_id, saved.ciphertext)))
        assert payload["inputs"] == {"namespace": "default", "target": "proof", "replicas": 2, "timeout": 5}
        assert b'"inputs"' not in saved.ciphertext
        assert "${{" not in json.dumps(payload)
        template = session.get(CustomWorkflow, uuid.UUID(row["id"]))
        assert b'"variables"' not in template.ciphertext
    values["replicas"] = 3
    second = client.post(path + "/review", json={"generation": 1, "inputs": values})
    assert second.json()["steps"][0]["replicas"] == 3
    command = {"review_id": reviewed.json()["id"], "confirm": row["name"]}
    assert client.post(path + "/run", json={**command, "inputs": values}).status_code == 422
    started = client.post(path + "/run", json=command)
    assert started.status_code == 202, started.text
    operation = client.get("/api/v1/operations/" + started.json()["id"]).json()
    assert operation["status"] == "succeeded", operation
    assert store.objects[DEPLOY]["spec"]["replicas"] == 2
    assert "inputs" not in operation["params"] and "variables" not in operation["params"]
    assert client.post(path + "/run", json=command).json()["id"] == started.json()["id"]
    assert "inputs" not in client.get(path + "/history").text


@pytest.mark.parametrize(
    "inputs",
    [
        {},
        {"target": "proof", "replicas": "2"},
        {"target": "proof", "replicas": True},
        {"target": "proof", "replicas": 1.5},
        {"target": "proof", "replicas": 6},
        {"target": "proof", "namespace": "kube-system"},
        {"target": "../escape"},
        {"target": "proof", "undeclared": "not-for-logs"},
        {"target": "$(touch /tmp/unwanted)"},
        {"target": "${{ inputs.namespace }}"},
    ],
)
def test_invalid_inputs_fail_before_any_dry_run_or_mutation(env, inputs):
    path, _ = create(env)
    before = len(env[2].requests)
    response = env[0].post(path + "/review", json={"generation": 1, "inputs": inputs})
    assert response.status_code == 422, response.text
    assert not any(method in {"PUT", "PATCH", "POST", "DELETE"} for method, *_ in env[2].requests[before:])
    assert "not-for-logs" not in response.text
    with get_session_factory()() as session:
        assert not any("not-for-logs" in log.message for log in session.scalars(select(OperationLog)))


def test_generation_binding_and_legacy_empty_body(env):
    path, row = create(env)
    assert env[0].post(path + "/review", json={"inputs": {"target": "proof"}}).status_code == 409
    reviewed = env[0].post(path + "/review", json={"generation": 1, "inputs": {"target": "proof"}}).json()
    assert (
        env[0]
        .put(path, json={"name": row["name"], "generation": 1, "document": "steps:\n- action: cluster.check"})
        .status_code
        == 200
    )
    assert env[0].post(path + "/review", json={"generation": 1, "inputs": {"target": "proof"}}).status_code == 409
    started = env[0].post(path + "/run", json={"review_id": reviewed["id"], "confirm": row["name"]})
    assert started.status_code == 202
    assert env[0].get("/api/v1/operations/" + started.json()["id"]).json()["status"] == "failed"
    assert env[0].post(path + "/review").status_code == 200


def test_boolean_and_embedded_text_references_are_data_only():
    doc = parse_document("""variables:
  flag: {type: boolean, default: false}
  count: {type: integer, default: 2}
steps:
- action: resource.wait
  kind: Pod
  name: "pod-${{ inputs.flag }}-${{ inputs.count }}"
""")
    values, steps = resolve(doc, {})
    assert values == {"flag": False, "count": 2} and steps[0].name == "pod-false-2"
    with pytest.raises(ValidationFailedError):
        resolve(doc, {"flag": "false"})
    # The default's presence and type must survive encrypted JSON roundtrips.
    loaded = Document.model_validate_json(doc.model_dump_json(exclude_unset=True))
    assert resolve(loaded, {})[1][0].name == "pod-false-2"


@pytest.mark.parametrize(
    "edit",
    [
        lambda d: d["variables"]["replicas"].update(default=True),
        lambda d: d["variables"]["replicas"].update(minimum=9, maximum=2),
        lambda d: d["variables"]["replicas"].update(default=9),
        lambda d: d["variables"]["replicas"].update(enum=[1, True]),
        lambda d: d["variables"]["target"].update(secret=True),
        lambda d: d["variables"]["target"].update(type="secret"),
        lambda d: d["variables"]["target"].update(default="proof"),
        lambda d: d["variables"]["target"].update(required=False),
        lambda d: d["variables"].update(unused={"type": "string"}),
        lambda d: d["steps"][0].update(action="${{ inputs.target }}"),
        lambda d: d["steps"][0].update(kind="${{ inputs.target }}"),
        lambda d: d["steps"][0].update(replicas="prefix-${{ inputs.replicas }}"),
        lambda d: d["steps"][0].update(name="${{ inputs.target.upper() }}"),
        lambda d: d["steps"][0].update(name="${{ inputs.missing }}"),
        lambda d: d["steps"][0].update(replicas="${{ inputs.target }}"),
    ],
)
def test_invalid_declarations_and_expressions_are_rejected(edit):
    raw = definition()
    edit(raw)
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(raw))


def test_duplicate_keys_null_values_and_request_bounds():
    with pytest.raises(ValidationFailedError):
        parse_document("steps:\n- action: cluster.check\nsteps:\n- action: cluster.check")
    for body in [
        {"inputs": {"name": None}},
        {"inputs": {"name": "x" * 254}},
        {"inputs": {"../path": "proof"}},
        {"generation": True},
    ]:
        with pytest.raises(ValueError):
            ReviewInput.model_validate(body)


def test_retry_resumes_frozen_inputs_without_resolving_again(env, monkeypatch):
    from app.modules.custom_workflows import service as workflows

    doc = definition()
    doc["variables"]["timeout"]["default"] = 1
    path, row = create(env, doc)
    env[2].objects[DEPLOY]["status"]["readyReplicas"] = 0
    reviewed = env[0].post(path + "/review", json={"generation": 1, "inputs": {"target": "proof"}})
    assert reviewed.status_code == 200, reviewed.text
    started = env[0].post(path + "/run", json={"review_id": reviewed.json()["id"], "confirm": row["name"]})
    operation_path = "/api/v1/operations/" + started.json()["id"]
    assert env[0].get(operation_path).json()["status"] == "failed"
    assert env[2].objects[DEPLOY]["spec"]["replicas"] == 2
    accepted = len(
        [
            1
            for method, path, params in env[2].requests
            if method == "PUT" and path == DEPLOY and not params.get("dryRun")
        ]
    )
    env[2].objects[DEPLOY]["status"]["readyReplicas"] = 3

    def no_resolution(*args):
        raise AssertionError("A retry must use its encrypted resolved plan")

    monkeypatch.setattr(workflows, "resolve", no_resolution)
    retry = env[0].post(operation_path + "/retry")
    assert retry.status_code == 202, retry.text
    assert env[0].get(operation_path).json()["status"] == "succeeded"
    assert (
        len(
            [
                1
                for method, path, params in env[2].requests
                if method == "PUT" and path == DEPLOY and not params.get("dryRun")
            ]
        )
        == accepted
    )


def test_input_schema_and_queued_variable_run_recheck_permissions(
    identity, monkeypatch, executor, recording_dispatcher
):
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
            "/api/v1/clusters/import", headers=headers, json={"name": "input-roles", "kubeconfig": kubeconfig_text()}
        )
        base = "/api/v1/clusters/" + imported.json()["cluster_id"] + "/custom-workflows"
        created = client.post(
            base, headers=headers, json={"name": "variable-roles", "document": yaml.safe_dump(definition())}
        )
        assert created.status_code == 201
        path = base + "/" + created.json()["id"]
        identity.role("operator")
        assert client.post(path + "/inputs", headers=headers).status_code == 200
        reviewed = client.post(path + "/review", headers=headers, json={"generation": 1, "inputs": {"target": "proof"}})
        assert reviewed.status_code == 200, reviewed.text
        monkeypatch.setattr(deps, "get_dispatcher", lambda: recording_dispatcher)
        queued = client.post(
            path + "/run", headers=headers, json={"review_id": reviewed.json()["id"], "confirm": "variable-roles"}
        )
        assert queued.status_code == 202
        identity.role("viewer")
        assert client.post(path + "/inputs", headers=headers).status_code == 403
        executor.execute(uuid.UUID(queued.json()["id"]))
        result = client.get("/api/v1/operations/" + queued.json()["id"], headers=headers).json()
        assert result["status"] == "failed" and store.objects[DEPLOY]["spec"]["replicas"] == 0
        assert "variables" not in client.get(base, headers=headers).text
    finally:
        kc.set_client_factory(None)


@pytest.mark.parametrize(
    "action,field", [("cluster.check", "name"), ("resource.restart", "replicas"), ("resource.scale", "timeout_seconds")]
)
def test_inputs_cannot_fill_parameters_ignored_by_an_action(action, field):
    text = {
        "variables": {
            "value": {"type": "string" if field == "name" else "integer", "default": "proof" if field == "name" else 1}
        },
        "steps": [{"action": action, "name": "proof", "replicas": 1, field: "${{ inputs.value }}"}],
    }
    with pytest.raises(ValidationFailedError):
        parse_document(yaml.safe_dump(text))
