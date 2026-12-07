"""Registration/rotation boundaries using real DB and the existing Kubernetes transport fixture."""

import copy
import json
import uuid

import pytest
import yaml
from sqlalchemy import select

from app.db.session import get_session_factory
from app.modules.cluster_lifecycle.models import Cluster
from app.modules.credentials.models import Credential
from app.orchestration.models import Operation, OperationStatus
from tests.fake_kube import kubeconfig_text
from tests.test_command_sessions import env, start  # noqa: F401
from tests.test_kubernetes import kube  # noqa: F401

ROOT = "/api/v1/clusters"


def register(client, name="registration", text=None):
    response = client.post(ROOT + "/import", json={"name": name, "kubeconfig": text or kubeconfig_text()})
    assert response.status_code == 202, response.text
    return response.json()["cluster_id"]


def credential(cid):
    with get_session_factory()() as db:
        row = db.get(Cluster, uuid.UUID(cid))
        value = db.get(Credential, row.access_credential_id)
        return value.id, value.ciphertext


@pytest.mark.parametrize("change", ["context", "cluster", "user", "duplicate", "reference"])
def test_structural_errors_are_actionable_without_internal_error_or_secret_echo(client, change):
    doc = yaml.safe_load(kubeconfig_text())
    if change == "context":
        doc["contexts"][0]["context"] = "private-sentinel"
    elif change == "cluster":
        doc["clusters"][0]["cluster"] = ["private-sentinel"]
    elif change == "user":
        doc["users"][0]["user"] = 42
    elif change == "duplicate":
        doc["contexts"].append(copy.deepcopy(doc["contexts"][0]))
    else:
        doc["contexts"][0]["context"]["cluster"] = {"private-sentinel": "value"}
    for path in [ROOT + "/import/inspect", ROOT + "/import"]:
        response = client.post(
            path, json={"kubeconfig": yaml.safe_dump(doc), **({"name": "bad"} if path.endswith("/import") else {})}
        )
        assert response.status_code == 422
        assert "private-sentinel" not in response.text


@pytest.mark.parametrize(
    "change",
    [
        "server_credentials",
        "server_query",
        "server_fragment",
        "bad_port",
        "typed_token",
        "impersonation",
        "token_file",
        "bad_base64",
    ],
)
def test_unsupported_contexts_and_secret_endpoint_metadata_are_safe(client, change):
    doc = yaml.safe_load(kubeconfig_text(auth="token"))
    cluster = doc["clusters"][0]["cluster"]
    user = doc["users"][0]["user"]
    if change == "server_credentials":
        cluster["server"] = "https://user:private-sentinel@host:6443"
    elif change == "server_query":
        cluster["server"] = "https://host:6443?token=private-sentinel"
    elif change == "server_fragment":
        cluster["server"] = "https://host:6443#private-sentinel"
    elif change == "bad_port":
        cluster["server"] = "https://host:999999"
    elif change == "typed_token":
        user["token"] = {"private-sentinel": "not-a-token"}
    elif change == "impersonation":
        user["as"] = "private-sentinel"
    elif change == "token_file":
        user["token-file"] = "/private-sentinel"
    else:
        cluster["certificate-authority-data"] = "private-sentinel"
    text = yaml.safe_dump(doc)
    inspected = client.post(ROOT + "/import/inspect", json={"kubeconfig": text})
    assert inspected.status_code == 200 and "private-sentinel" not in inspected.text
    imported = client.post(ROOT + "/import", json={"name": "bad", "kubeconfig": text})
    assert imported.status_code == 422 and "private-sentinel" not in imported.text


def test_size_limits_before_parse_and_after_minification_match(client, kube):
    response = client.post(ROOT + "/import/inspect", json={"kubeconfig": "#" + ("x" * (512 * 1024))})
    assert response.status_code == 422 and "512 KiB" in response.text
    doc = yaml.safe_load(kubeconfig_text())
    doc["clusters"][0]["cluster"]["extensions"] = [{"name": "large", "extension": {"data": "x" * 270000}}]
    cid = register(client, text=yaml.safe_dump(doc))
    assert credential(cid)[0]


def test_independent_duplicate_endpoint_registrations_do_not_delete_each_other(client, kube):
    first = register(client, "duplicate-a")
    second = register(client, "duplicate-b")
    first_id, _ = credential(first)
    second_id, _ = credential(second)
    assert first_id != second_id
    assert (
        client.post(ROOT + "/import", json={"name": "duplicate-a", "kubeconfig": kubeconfig_text()}).status_code == 409
    )
    assert client.post(ROOT + "/" + first + "/unregister", params={"confirm": "duplicate-a"}).status_code == 204
    assert client.get(ROOT + "/" + second + "/health").status_code == 200
    with get_session_factory()() as db:
        assert db.get(Credential, first_id) is None and db.get(Credential, second_id) is not None


def test_unregister_legacy_shared_credential_preserves_the_other_registration(client, kube):
    first = register(client, "shared-a")
    second = register(client, "shared-b")
    shared, _ = credential(first)
    with get_session_factory()() as db:
        db.get(Cluster, uuid.UUID(second)).access_credential_id = shared
        db.commit()
    assert client.post(ROOT + "/" + first + "/unregister", params={"confirm": "shared-a"}).status_code == 204
    assert client.get(ROOT + "/" + second + "/health").status_code == 200
    with get_session_factory()() as db:
        assert db.get(Credential, shared) is not None


def test_bound_credential_rotation_validates_before_saving_and_refreshes_connection(client, kube):
    cid = register(client)
    ident, before = credential(cid)
    endpoint = "/api/v1/credentials/" + str(ident) + "/secret"
    assert client.put(endpoint, json={"secret_value": "clusters: []\ncontexts: []"}).status_code == 422
    assert credential(cid)[1] == before
    doc = yaml.safe_load(kubeconfig_text(auth="token"))
    doc["users"][0]["user"]["token"] = "replacement-private-sentinel"
    doc["clusters"][0]["cluster"]["server"] = "https://new-api.example.test:6443"
    rotated = client.put(endpoint, json={"secret_value": yaml.safe_dump(doc)})
    assert rotated.status_code == 200 and "replacement-private-sentinel" not in rotated.text
    detail = client.get(ROOT + "/" + cid).json()
    assert detail["health"] is None and detail["api_endpoint"] == "https://new-api.example.test:6443"
    assert detail["health_error"]["code"] == "credentials_updated"
    assert client.post(ROOT + "/" + cid + "/connect").status_code == 202
    assert kube.targets[-1].kubeconfig.token == "replacement-private-sentinel"
    assert kube.targets[-1].server == "https://new-api.example.test:6443"
    assert client.get(ROOT + "/" + cid).json()["health_error"] is None
    audits = client.get("/api/v1/audit-events").json()
    assert "replacement-private-sentinel" not in json.dumps(audits)


def test_active_cluster_operation_blocks_connection_rotation_and_unregister(client, kube):
    cid = register(client)
    ident, before = credential(cid)
    with get_session_factory()() as db:
        op = db.scalars(select(Operation).where(Operation.params["cluster_id"].as_string() == cid)).first()
        op.status = OperationStatus.RUNNING
        db.commit()
    assert (
        client.put(
            "/api/v1/credentials/" + str(ident) + "/secret", json={"secret_value": kubeconfig_text()}
        ).status_code
        == 409
    )
    assert (
        client.put(ROOT + "/" + cid + "/connection", json={"server_override": "https://new.test:6443"}).status_code
        == 409
    )
    assert client.post(ROOT + "/" + cid + "/unregister", params={"confirm": "registration"}).status_code == 409
    assert credential(cid)[1] == before


def test_active_and_closing_sessions_block_credential_replacement(env):
    client, cid, store = env
    row = start(env)
    ident, before = credential(cid)
    path = "/api/v1/credentials/" + str(ident) + "/secret"
    assert client.put(path, json={"secret_value": kubeconfig_text()}).status_code == 409
    store.fail_cleanup = True
    assert client.post(ROOT + "/" + cid + "/command-sessions/" + row["id"] + "/close").status_code == 202
    assert client.put(path, json={"secret_value": kubeconfig_text()}).status_code == 409
    assert credential(cid)[1] == before
    store.fail_cleanup = False
    from app.modules.command_center import sessions

    assert sessions.cleanup(uuid.UUID(row["id"]))
