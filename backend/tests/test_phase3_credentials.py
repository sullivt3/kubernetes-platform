"""Phase 3 Step 4: the credential lifecycle.

- 03a: every credential shows its users (machines, provider connections, clusters,
  notification destinations) with their last check; deleting one in use is refused, naming them.
- 03b: replacing a secret records the rotation, marks users checked before it as needing a
  check, and re-validation re-checks them with their own operations; a failure is visible.
- 03c: secret values never appear in API responses, errors, audit records, operation rows or
  logs, for every credential kind, including against a provider that echoes the request back.
- 03d: credentials follow the tenant scope, viewers read metadata only, and create, replace,
  re-validate and delete are audited.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.core.errors import ValidationFailedError
from app.db.session import get_session_factory
from app.modules.infrastructure.host_access import HostAccessError
from app.modules.infrastructure.ssh import load_private_key
from app.modules.kubernetes import client as kclient
from app.modules.kubernetes.client import ClusterAuthError
from app.modules.organizations.models import Project
from app.modules.providers import http
from app.modules.providers.http import HttpRequest, HttpResponse, TlsPolicy
from app.orchestration.models import Operation, OperationStatus
from tests.fake_hosts import FakeCluster
from tests.fake_kube import FakeKube, kubeconfig_text
from tests.fake_proxmox import TOKEN_ID, TOKEN_SECRET, FakeProxmox
from tests.test_cluster_lifecycle import API, PRIVATE_KEY, ssh_credential
from tests.test_cluster_lifecycle import fleet as fleet
from tests.test_identity import identity  # noqa: F401
from tests.test_kubernetes import kube as kube

PROXMOX_CONFIG = {"api_url": "https://pve.lab:8006", "token_id": TOKEN_ID, "node": "pve1", "template_vmid": 9000}


def _credential(client: TestClient, name: str, kind: str, secret: str, **extra: Any) -> str:
    response = client.post(f"{API}/credentials", json={"name": name, "kind": kind, "secret_value": secret, **extra})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def _detail(client: TestClient, credential_id: str) -> dict[str, Any]:
    response = client.get(f"{API}/credentials/{credential_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


def _listed(client: TestClient, credential_id: str) -> dict[str, Any]:
    return next(c for c in client.get(f"{API}/credentials").json()["items"] if c["id"] == credential_id)


def _register(client: TestClient, credential_id: str, name: str = "cp-1", host: str = "10.0.0.11") -> str:
    response = client.post(f"{API}/machines", json={"name": name, "host": host, "credential_id": credential_id})
    assert response.status_code == 201, response.text
    assert response.json()["operation"]["status"] == "succeeded", response.json()["operation"]
    return str(response.json()["machine"]["id"])


def _audit(client: TestClient, action: str) -> list[dict[str, Any]]:
    events = client.get(f"{API}/audit-events", params={"limit": 200}).json()["items"]
    return [e for e in events if e["action"] == action]


def _replace(client: TestClient, credential_id: str, secret: str) -> dict[str, Any]:
    response = client.put(f"{API}/credentials/{credential_id}/secret", json={"secret_value": secret})
    assert response.status_code == 200, response.text
    return dict(response.json())


def _revalidate(client: TestClient, credential_id: str) -> list[dict[str, Any]]:
    response = client.post(f"{API}/credentials/{credential_id}/revalidate")
    assert response.status_code == 202, response.text
    return list(response.json()["results"])


@pytest.fixture
def pve() -> Iterator[FakeProxmox]:
    fake = FakeProxmox()
    http.set_transport(fake)
    yield fake
    http.set_transport(None)


# --- 03a: usage before delete ----------------------------------------------------------------


def test_usage_names_every_user_and_unused_credentials_show_as_unused(client: TestClient, fleet: FakeCluster) -> None:
    used = ssh_credential(client)
    spare = _credential(client, "spare-key", "ssh_private_key", PRIVATE_KEY)
    machine_id = _register(client, used)

    detail = _detail(client, used)
    assert detail["used_by"] == ["machine 'cp-1'"]
    [usage] = detail["usages"]
    assert (usage["kind"], usage["id"], usage["name"], usage["state"]) == ("machine", machine_id, "cp-1", "ok")
    assert usage["checked_at"] and usage["revalidatable"] is True
    assert _listed(client, used)["usage"] == {"total": 1, "failing": 0, "needs_check": 0}
    assert _listed(client, spare)["usage"] == {"total": 0, "failing": 0, "needs_check": 0}
    assert _detail(client, spare)["usages"] == []

    refused = client.delete(f"{API}/credentials/{used}", params={"confirm": "fleet-key"})
    assert refused.status_code == 409
    details = refused.json()["error"]["details"]
    assert details["used_by"] == ["machine 'cp-1'"]
    assert details["usages"] == [{"kind": "machine", "id": machine_id, "name": "cp-1"}]

    assert client.delete(f"{API}/machines/{machine_id}", params={"confirm": "cp-1"}).status_code == 204
    assert client.delete(f"{API}/credentials/{used}", params={"confirm": "fleet-key"}).status_code == 204


def test_a_refused_login_shows_the_credential_as_failing(client: TestClient, fleet: FakeCluster) -> None:
    credential_id = ssh_credential(client)
    machine_id = _register(client, credential_id)
    fleet.hosts["10.0.0.11:22"].refuse_auth = True
    operation = client.post(f"{API}/machines/{machine_id}/inspect", json={}).json()
    assert operation["status"] == "failed" and operation["error"]["code"] == "ssh_auth_failed"

    [usage] = _detail(client, credential_id)["usages"]
    assert usage["state"] == "failing" and "refused" in usage["message"]
    assert _listed(client, credential_id)["usage"]["failing"] == 1

    # An unreachable machine is not the credential's fault.
    fleet.hosts["10.0.0.11:22"].refuse_auth = False
    with get_session_factory()() as db:
        from app.modules.infrastructure.models import Machine, MachineConnectivity

        machine = db.get(Machine, uuid.UUID(machine_id))
        machine.connectivity_status = MachineConnectivity.UNREACHABLE
        machine.connectivity_error = "timed out"
        db.commit()
    [usage] = _detail(client, credential_id)["usages"]
    assert usage["state"] == "other_issue" and _listed(client, credential_id)["usage"]["failing"] == 0


def test_provider_connection_and_cluster_users_are_listed(client: TestClient, pve: FakeProxmox, kube: FakeKube) -> None:
    token = _credential(client, "pve-token", "proxmox_api_token", TOKEN_SECRET)
    created = client.post(
        f"{API}/provider-connections",
        json={"name": "pve", "provider_type": "proxmox", "credential_id": token, "config": PROXMOX_CONFIG},
    )
    assert created.status_code == 201 and created.json()["operation"]["status"] == "succeeded", created.text
    [usage] = _detail(client, token)["usages"]
    assert (usage["kind"], usage["name"], usage["state"]) == ("provider_connection", "pve", "ok")

    imported = client.post(f"{API}/clusters/import", json={"name": "prod", "kubeconfig": kubeconfig_text()})
    assert imported.status_code == 202, imported.text
    cluster_credential = next(
        c["id"] for c in client.get(f"{API}/credentials").json()["items"] if c["kind"] == "kubeconfig"
    )
    [usage] = _detail(client, cluster_credential)["usages"]
    assert (usage["kind"], usage["name"], usage["state"]) == ("cluster", "prod", "ok")
    assert usage["id"] == imported.json()["cluster_id"]


# --- 03b: rotation and re-validation ---------------------------------------------------------


def test_rotation_needs_a_check_and_revalidation_shows_success_and_failure(
    client: TestClient, fleet: FakeCluster
) -> None:
    credential_id = ssh_credential(client)
    machine_id = _register(client, credential_id)

    rotated = _replace(client, credential_id, PRIVATE_KEY.replace("fake", "rotated"))
    assert rotated["rotated_at"] and rotated["usage"] == {"total": 1, "failing": 0, "needs_check": 1}
    [usage] = _detail(client, credential_id)["usages"]
    assert usage["state"] == "needs_check"

    [result] = _revalidate(client, credential_id)
    assert (result["kind"], result["id"], result["status"]) == ("machine", machine_id, "started")
    operation = client.get(f"{API}/operations/{result['operation_id']}").json()
    assert operation["type"] == "machine.inspect" and operation["status"] == "succeeded"
    assert _detail(client, credential_id)["usages"][0]["state"] == "ok"

    # The new secret is refused: re-validation fails and the credential shows as failing.
    fleet.hosts["10.0.0.11:22"].refuse_auth = True
    _replace(client, credential_id, PRIVATE_KEY.replace("fake", "wrong"))
    [result] = _revalidate(client, credential_id)
    assert client.get(f"{API}/operations/{result['operation_id']}").json()["status"] == "failed"
    [usage] = _detail(client, credential_id)["usages"]
    assert usage["state"] == "failing"
    assert _listed(client, credential_id)["usage"] == {"total": 1, "failing": 1, "needs_check": 0}

    assert len(_audit(client, "credential.rotate")) == 2
    [first, _second] = sorted(_audit(client, "credential.revalidate"), key=lambda e: e["occurred_at"])
    assert first["details"] == {"started": ["machine:cp-1"], "skipped": []}
    assert first["resource_name"] == "fleet-key"


def test_revalidation_skips_a_busy_user_and_says_why(client: TestClient, fleet: FakeCluster) -> None:
    credential_id = ssh_credential(client)
    machine_id = _register(client, credential_id)
    with get_session_factory()() as db:
        operation = db.scalars(select(Operation).where(Operation.target_id == machine_id)).first()
        assert operation is not None
        operation.status = OperationStatus.RUNNING
        db.commit()
    [result] = _revalidate(client, credential_id)
    assert result["status"] == "skipped" and result["operation_id"] is None and result["reason"]
    assert _audit(client, "credential.revalidate")[0]["details"] == {"started": [], "skipped": ["machine:cp-1"]}


def test_connection_and_cluster_revalidation(client: TestClient, pve: FakeProxmox, kube: FakeKube) -> None:
    token = _credential(client, "pve-token", "proxmox_api_token", TOKEN_SECRET)
    client.post(
        f"{API}/provider-connections",
        json={"name": "pve", "provider_type": "proxmox", "credential_id": token, "config": PROXMOX_CONFIG},
    )
    _replace(client, token, "00000000-0000-0000-0000-000000000000")
    assert _detail(client, token)["usages"][0]["state"] == "needs_check"
    [result] = _revalidate(client, token)
    assert client.get(f"{API}/operations/{result['operation_id']}").json()["type"] == "provider.validate"
    [usage] = _detail(client, token)["usages"]
    assert usage["state"] == "failing", usage
    _replace(client, token, TOKEN_SECRET)
    _revalidate(client, token)
    assert _detail(client, token)["usages"][0]["state"] == "ok"

    imported = client.post(f"{API}/clusters/import", json={"name": "prod", "kubeconfig": kubeconfig_text()})
    cluster_id = imported.json()["cluster_id"]
    with get_session_factory()() as db:
        from app.modules.cluster_lifecycle.models import Cluster

        kubeconfig = str(db.get(Cluster, uuid.UUID(cluster_id)).access_credential_id)
    _replace(client, kubeconfig, kubeconfig_text(auth="token"))
    assert _detail(client, kubeconfig)["usages"][0]["state"] == "needs_check"

    # The Kubernetes API rejects the new token: the connection test fails and shows as failing.
    class Rejecting(FakeKube):
        def request(self, method: str, path: str, **_: Any) -> tuple[int, bytes]:
            raise ClusterAuthError(
                "The Kubernetes API rejected the platform's credentials (HTTP 401)",
                details={"path": path, "http_status": 401, "category": "authentication"},
            )

    kclient.set_client_factory(Rejecting().factory)
    kclient.forget(uuid.UUID(cluster_id))
    [result] = _revalidate(client, kubeconfig)
    assert client.get(f"{API}/operations/{result['operation_id']}").json()["type"] == "cluster.connect"
    [usage] = _detail(client, kubeconfig)["usages"]
    assert usage["state"] == "failing", usage

    kclient.set_client_factory(kube.factory)
    kclient.forget(uuid.UUID(cluster_id))
    _revalidate(client, kubeconfig)
    assert _detail(client, kubeconfig)["usages"][0]["state"] == "ok"


def test_notification_destinations_are_users_that_need_review_after_rotation(
    client: TestClient, session: Any, principal: Any, kube: FakeKube, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.secrets import get_secret_store
    from app.modules.kubernetes.service import KubernetesService
    from app.modules.notifications import service as ns
    from app.modules.notifications import transport
    from app.modules.notifications.schema import DestinationInput

    monkeypatch.setattr(transport, "resolve", lambda *_: ["93.184.216.34"])
    monkeypatch.setattr(transport, "verify", lambda *_: None)
    imported = client.post(f"{API}/clusters/import", json={"name": "prod", "kubeconfig": kubeconfig_text()})
    cluster_id = uuid.UUID(imported.json()["cluster_id"])
    token = _credential(client, "hook-token", "generic_token", "hook-token-v1")
    service = KubernetesService(session, get_secret_store(), None)
    body = DestinationInput(
        name="hook", kind="webhook", url="https://receiver.example/path", credential_id=uuid.UUID(token)
    )
    plan = ns.review(service, principal, cluster_id, body)
    ns.approve(service, principal, cluster_id, plan["id"], "hook")

    [usage] = _detail(client, token)["usages"]
    assert (usage["kind"], usage["name"], usage["state"]) == ("notification_destination", "hook", "ok")
    assert usage["cluster_id"] == str(cluster_id) and usage["cluster_name"] == "prod"
    assert usage["revalidatable"] is False

    _replace(client, token, "hook-token-v2")
    [usage] = _detail(client, token)["usages"]
    assert usage["state"] == "needs_check" and "review" in usage["message"]
    [result] = _revalidate(client, token)
    assert result["status"] == "skipped" and "Review" in result["reason"]

    # Deleting used to silently detach the destination (SET NULL); it is now refused.
    refused = client.delete(f"{API}/credentials/{token}", params={"confirm": "hook-token"})
    assert refused.status_code == 409
    assert refused.json()["error"]["details"]["used_by"] == ["notification destination 'hook'"]


# --- 03c: redaction, per kind -----------------------------------------------------------------

CANARY = "kp-canary-7f3a9c"
CANARY_2 = "kp-canary-rotated-51d0"


def _secret(kind: str, canary: str) -> str:
    if kind == "ssh_private_key":
        return f"-----BEGIN OPENSSH PRIVATE KEY-----\n{canary}\n-----END OPENSSH PRIVATE KEY-----\n"
    if kind == "kubeconfig":
        doc = yaml.safe_load(kubeconfig_text(auth="token"))
        doc["users"][0]["user"]["token"] = canary
        return str(yaml.safe_dump(doc))
    if kind == "gcp_service_account":
        return json.dumps({"type": "service_account", "project_id": "lab", "private_key": canary})
    return canary


def _invalid(kind: str, canary: str) -> str | None:
    """A value of the right size that fails the kind's structure check, carrying the canary."""
    return {
        "ssh_private_key": f"not a key {canary}",
        "kubeconfig": f"token: {canary}",
        "gcp_service_account": json.dumps({"type": "user", "secret": canary}),
    }.get(kind)


def _absent(needle: str, haystack: str) -> None:
    """Fail with where the secret appeared, so a leak is easy to trace."""
    at = haystack.find(needle)
    assert at < 0, f"secret found: ...{haystack[max(0, at - 300) : at + 60]}..."


def _database_text() -> str:
    """Every row of every table as JSON text: no column anywhere may hold a plaintext secret."""
    with get_session_factory()() as db:
        tables = db.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename <> 'alembic_version'")
        ).all()
        return "\n".join(
            row for table in tables for row in db.scalars(text(f'SELECT row_to_json(t)::text FROM "{table}" t'))
        )


ALL_KINDS = [
    "ssh_private_key",
    "ssh_password",
    "kubeconfig",
    "proxmox_api_token",
    "vsphere_password",
    "aws_access_key",
    "azure_service_principal",
    "gcp_service_account",
    "generic_token",
]


@pytest.mark.parametrize("kind", ALL_KINDS)
def test_secret_values_never_leave_the_store(client: TestClient, kind: str, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    seen: list[str] = []
    created = client.post(
        f"{API}/credentials",
        json={"name": "probe", "kind": kind, "secret_value": _secret(kind, CANARY), "public_metadata": {"user": "a"}},
    )
    assert created.status_code == 201, created.text
    credential_id = created.json()["id"]
    seen += [created.text, client.get(f"{API}/credentials").text, client.get(f"{API}/credentials/{credential_id}").text]
    seen.append(
        client.put(f"{API}/credentials/{credential_id}/secret", json={"secret_value": _secret(kind, CANARY_2)}).text
    )
    invalid = _invalid(kind, CANARY_2)
    if invalid is not None:
        for response in (
            client.put(f"{API}/credentials/{credential_id}/secret", json={"secret_value": invalid}),
            client.post(f"{API}/credentials", json={"name": "bad", "kind": kind, "secret_value": invalid}),
        ):
            assert response.status_code == 422
            seen.append(response.text)
    seen.append(client.post(f"{API}/credentials/{credential_id}/revalidate").text)
    seen.append(client.delete(f"{API}/credentials/{credential_id}", params={"confirm": "wrong"}).text)
    seen.append(client.get(f"{API}/audit-events", params={"limit": 200}).text)
    seen.append(_database_text())
    seen.append(caplog.text)
    assert client.delete(f"{API}/credentials/{credential_id}", params={"confirm": "probe"}).status_code == 204
    seen.append(client.get(f"{API}/audit-events", params={"limit": 200}).text)
    joined = "\n".join(seen)
    _absent(CANARY, joined)
    _absent(CANARY_2, joined)
    actions = {e["action"] for e in client.get(f"{API}/audit-events", params={"limit": 200}).json()["items"]}
    assert {"credential.create", "credential.rotate", "credential.revalidate", "credential.delete"} <= actions


def test_an_invalid_private_key_error_does_not_quote_the_key() -> None:
    body = "b3BlbnNzaC1rZXktdjEAAAAA" + CANARY
    with pytest.raises(HostAccessError) as error:
        load_private_key(f"-----BEGIN OPENSSH PRIVATE KEY-----\n{body}\n-----END OPENSSH PRIVATE KEY-----\n")
    assert CANARY not in str(error.value) and body not in str(error.value)


@pytest.mark.parametrize("kind", ["ssh_private_key", "ssh_password"])
def test_ssh_secrets_stay_out_of_operations_when_login_is_refused(
    client: TestClient, fleet: FakeCluster, kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fleet.hosts["10.0.0.11:22"].refuse_auth = True
    credential_id = _credential(client, "probe", kind, _secret(kind, CANARY), public_metadata={"username": "ops"})
    response = client.post(
        f"{API}/machines", json={"name": "cp-1", "host": "10.0.0.11", "credential_id": credential_id}
    )
    operation = response.json()["operation"]
    assert operation["status"] == "failed" and operation["error"]["code"] == "ssh_auth_failed"
    logs = client.get(f"{API}/operations/{operation['id']}/logs").text
    joined = "\n".join([response.text, logs, _database_text(), caplog.text, client.get(f"{API}/machines").text])
    _absent(CANARY, joined)


def test_kubeconfig_secret_stays_out_of_operations_when_the_api_rejects_it(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    class Rejecting(FakeKube):
        def request(self, method: str, path: str, **_: Any) -> tuple[int, bytes]:
            raise ClusterAuthError(
                "The Kubernetes API rejected the platform's credentials (HTTP 401)",
                details={"path": path, "http_status": 401, "category": "authentication"},
            )

    kclient.set_client_factory(Rejecting().factory)
    try:
        response = client.post(
            f"{API}/clusters/import", json={"name": "prod", "kubeconfig": _secret("kubeconfig", CANARY)}
        )
        assert response.status_code == 202, response.text
    finally:
        kclient.set_client_factory(None)
    operation_id = response.json()["operation"]["id"]
    operation = client.get(f"{API}/operations/{operation_id}").json()
    assert operation["status"] == "failed", operation
    logs = client.get(f"{API}/operations/{operation_id}/logs").text
    cluster = client.get(f"{API}/clusters/{response.json()['cluster_id']}").text
    joined = "\n".join([response.text, json.dumps(operation), logs, cluster, _database_text(), caplog.text])
    _absent(CANARY, joined)


def _echo(request: HttpRequest, _tls: TlsPolicy) -> HttpResponse:
    """A hostile provider: every rejection quotes the full request, headers and body."""
    quoted = f"{request.method} {request.url} {json.dumps(dict(request.headers))} {(request.body or b'').decode()}"
    body = {
        "error": {"code": "Unauthorized", "message": quoted},
        "error_description": quoted,
        "message": quoted,
        "errors": [{"message": quoted}],
    }
    if "amazonaws.com" in request.url:
        xml = (
            "<ErrorResponse><Error><Code>InvalidClientTokenId</Code>"
            f"<Message>{quoted}</Message></Error></ErrorResponse>"
        )
        return HttpResponse(403, {"Content-Type": "text/xml"}, xml.encode())
    return HttpResponse(401, {"Content-Type": "application/json"}, json.dumps(body).encode())


def _gcp_key(canary: str) -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        .private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        .decode()
    )
    return json.dumps(
        {
            "type": "service_account",
            "project_id": "lab-project",
            "private_key_id": canary,
            "private_key": pem,
            "client_email": "platform@lab-project.iam.gserviceaccount.com",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


PROVIDERS: dict[str, tuple[str, dict[str, Any]]] = {
    "proxmox_api_token": ("proxmox", PROXMOX_CONFIG),
    "vsphere_password": ("vsphere", {"server": "vc.lab", "username": "admin@vsphere.local", "datacenter": "dc"}),
    "aws_access_key": ("aws", {"access_key_id": "AKIAIOSFODNN7EXAMPLE", "region": "eu-west-1"}),
    "azure_service_principal": (
        "azure",
        {"tenant_id": str(uuid.uuid4()), "client_id": str(uuid.uuid4()), "subscription_id": str(uuid.uuid4())},
    ),
    "gcp_service_account": ("gcp", {"project_id": "lab-project"}),
}


@pytest.mark.parametrize("kind", list(PROVIDERS))
def test_provider_secrets_stay_out_of_operations_even_when_the_provider_echoes_them(
    client: TestClient, kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    provider_type, config = PROVIDERS[kind]
    secret = _gcp_key(CANARY) if kind == "gcp_service_account" else CANARY
    pem_line = json.loads(secret)["private_key"].splitlines()[1] if kind == "gcp_service_account" else CANARY
    credential_id = _credential(client, "probe", kind, secret)
    http.set_transport(_echo)
    try:
        response = client.post(
            f"{API}/provider-connections",
            json={"name": "probe", "provider_type": provider_type, "credential_id": credential_id, "config": config},
        )
    finally:
        http.set_transport(None)
    assert response.status_code == 201, response.text
    operation = response.json()["operation"]
    assert operation["status"] == "failed", operation
    logs = client.get(f"{API}/operations/{operation['id']}/logs").text
    listed = client.get(f"{API}/provider-connections").text
    joined = "\n".join([response.text, logs, listed, _database_text(), caplog.text])
    _absent(pem_line, joined)
    if kind != "gcp_service_account":
        _absent(CANARY, joined)
    [usage] = _detail(client, credential_id)["usages"]
    assert usage["state"] == "failing"


# --- 03d: scope, viewers and audit ------------------------------------------------------------


def test_credentials_follow_the_project_and_viewers_read_metadata_only(identity, fleet: FakeCluster) -> None:
    headers = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    with get_session_factory()() as db:
        peer = Project(organization_id=identity.organization_id, name="Peer", slug="peer")
        db.add(peer)
        db.commit()
        peer_id = peer.id
    first = {**headers, "X-Project-ID": str(identity.project_id)}
    other = {**headers, "X-Project-ID": str(peer_id)}
    created = identity.client.post(
        f"{API}/credentials",
        headers=first,
        json={"name": "team-key", "kind": "ssh_private_key", "secret_value": PRIVATE_KEY},
    )
    assert created.status_code == 201, created.text
    credential_id = created.json()["id"]
    assert created.json()["project_id"] == str(identity.project_id)

    # The project and the entire organization see it; a sibling project does not.
    assert identity.client.get(f"{API}/credentials/{credential_id}", headers=first).status_code == 200
    assert identity.client.get(f"{API}/credentials/{credential_id}", headers=headers).status_code == 200
    assert identity.client.get(f"{API}/credentials", headers=other).json()["total"] == 0
    for method, path in (
        ("GET", ""),
        ("PUT", "/secret"),
        ("POST", "/revalidate"),
        ("DELETE", "?confirm=team-key"),
    ):
        body = {"secret_value": PRIVATE_KEY} if method == "PUT" else None
        response = identity.client.request(method, f"{API}/credentials/{credential_id}{path}", headers=other, json=body)
        assert response.status_code == 404, (method, path, response.text)
    # Names are unique per organization, across projects.
    duplicate = identity.client.post(
        f"{API}/credentials",
        headers=other,
        json={"name": "team-key", "kind": "ssh_private_key", "secret_value": PRIVATE_KEY},
    )
    assert duplicate.status_code == 409
    # A sibling project cannot use it for a machine.
    refused = identity.client.post(
        f"{API}/machines",
        headers=other,
        json={"name": "cp-1", "host": "10.0.0.11", "credential_id": credential_id},
    )
    assert refused.status_code in (404, 422), refused.text

    identity.role("viewer")
    viewer = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    detail = identity.client.get(f"{API}/credentials/{credential_id}", headers=viewer)
    assert detail.status_code == 200 and "usages" in detail.json()
    assert "secret_value" not in detail.text and "ciphertext" not in detail.text
    for method, path, body in (
        ("POST", "", {"name": "x", "kind": "generic_token", "secret_value": "v"}),
        ("PUT", f"/{credential_id}/secret", {"secret_value": PRIVATE_KEY}),
        ("POST", f"/{credential_id}/revalidate", None),
        ("DELETE", f"/{credential_id}?confirm=team-key", None),
    ):
        response = identity.client.request(method, f"{API}/credentials{path}", headers=viewer, json=body)
        assert response.status_code == 403, (method, path, response.text)


def test_validation_errors_never_echo_the_value() -> None:
    from app.modules.credentials.models import CredentialKind
    from app.modules.credentials.service import _validate_payload

    for kind in CredentialKind:
        invalid = _invalid(kind.value, CANARY)
        if invalid is None:
            continue
        with pytest.raises(ValidationFailedError) as error:
            _validate_payload(kind, invalid)
        assert CANARY not in error.value.message and CANARY not in json.dumps(error.value.details)
