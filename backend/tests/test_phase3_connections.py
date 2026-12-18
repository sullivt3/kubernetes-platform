"""Phase 3 Step 8: provider connections as a managed lifecycle.

- 08a: a connection shows its provider and preview status, credential (name and kind only),
  endpoint, TLS mode, latest validation run and result, and the machines it owns.
- 08b: validation is explicit and repeatable; a failure says why (auth, TLS, unreachable,
  rejected, identity changed) and never contains the credential.
- 08c: an identity field (endpoint, account, project) cannot change while the connection owns
  machines; without machines the change needs a new validation before provisioning. Validation
  that reaches another account or engine while machines exist fails instead of adopting it.
  Delete stays refused while machines belong to the connection, naming them.
- 08d: an import is checked against the server's own discovery result, and only a machine with
  the platform's ownership marker gets lifecycle control (power, network, destroy).

Local Docker runs against the fake engine, Proxmox against the fake API, AWS and Azure against
recorded responses; nothing contacts a real provider.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import get_session_factory
from app.modules.auditing.models import AuditEvent
from app.modules.infrastructure.models import Machine, MachineLifecycleState, ProviderConnection
from app.modules.providers import http
from app.modules.providers.http import HttpRequest, HttpResponse, ProviderTlsError, ProviderUnreachableError, TlsPolicy
from app.modules.providers.registry import provider_registry
from app.modules.providers.types import ProviderType
from app.orchestration.models import Operation, OperationStatus
from tests.fake_docker import FakeDocker
from tests.fake_hosts import FakeCluster
from tests.fake_proxmox import TOKEN_ID, TOKEN_SECRET, FakeProxmox, Vm
from tests.test_infrastructure_providers import CLIENT, SUB, TENANT, aws_api, azure_api
from tests.test_infrastructure_providers import transport as transport
from tests.test_provisioning_api import engine as engine
from tests.test_provisioning_api import fleet as fleet
from tests.test_provisioning_api import local_connection
from tests.test_provisioning_api import ssh_key_credential as ssh_key_credential

API = "/api/v1"
PROXMOX = {"api_url": "https://pve.lab:8006", "token_id": TOKEN_ID, "node": "pve1", "template_vmid": 9000}
AWS_SECRET = "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"


@pytest.fixture
def pve() -> Iterator[FakeProxmox]:
    fake = FakeProxmox()
    http.set_transport(fake)
    yield fake
    http.set_transport(None)


def credential(client: TestClient, name: str, kind: str, secret: str) -> str:
    response = client.post(f"{API}/credentials", json={"name": name, "kind": kind, "secret_value": secret})
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def proxmox_connection(client: TestClient, secret: str = TOKEN_SECRET, **config: Any) -> dict[str, Any]:
    credential_id = credential(client, f"pve-{uuid.uuid4().hex[:6]}", "proxmox_api_token", secret)
    response = client.post(
        f"{API}/provider-connections",
        json={
            "name": f"Proxmox {uuid.uuid4().hex[:6]}",
            "provider_type": "proxmox",
            "config": {**PROXMOX, **config},
            "credential_id": credential_id,
        },
    )
    assert response.status_code == 201, response.text
    return dict(response.json()["connection"])


def aws_connection(client: TestClient, secret: str = AWS_SECRET) -> dict[str, Any]:
    credential_id = credential(client, f"aws-{uuid.uuid4().hex[:6]}", "aws_access_key", secret)
    response = client.post(
        f"{API}/provider-connections",
        json={
            "name": "AWS lab",
            "provider_type": "aws",
            "config": {"access_key_id": "AKIAIOSFODNN7EXAMPLE", "region": "eu-west-1"},
            "credential_id": credential_id,
        },
    )
    assert response.status_code == 201, response.text
    return dict(response.json()["connection"])


def own(connection_id: str, name: str, *, provisioned: bool = True) -> str:
    """Record a machine that belongs to the connection (as provisioning or an import would)."""
    with get_session_factory()() as session:
        connection = session.get(ProviderConnection, uuid.UUID(connection_id))
        assert connection is not None
        machine = Machine(
            organization_id=connection.organization_id,
            project_id=connection.project_id,
            name=name,
            provider_connection_id=connection.id,
            external_id=f"ext-{name}",
            lifecycle_state=MachineLifecycleState.READY,
            provisioned=provisioned,
        )
        session.add(machine)
        session.commit()
        return str(machine.id)


def forget(machine_id: str) -> None:
    with get_session_factory()() as session:
        session.delete(session.get(Machine, uuid.UUID(machine_id)))
        session.commit()


def get(client: TestClient, connection_id: str) -> dict[str, Any]:
    response = client.get(f"{API}/provider-connections/{connection_id}")
    assert response.status_code == 200, response.text
    return dict(response.json())


def validate(client: TestClient, connection_id: str) -> dict[str, Any]:
    response = client.post(f"{API}/provider-connections/{connection_id}/validate")
    assert response.status_code == 202, response.text
    return dict(response.json())


# ---- 08a: what a connection shows ----------------------------------------------------


def test_a_connection_shows_provider_credential_endpoint_tls_validation_and_machines(
    client: TestClient, engine: FakeDocker, pve: FakeProxmox
) -> None:
    local = local_connection(client)
    assert (local["endpoint"], local["tls_mode"]) == (
        "Default Docker socket (DOCKER_HOST or the system default)",
        "local_socket",
    )
    assert local["tls_detail"] == "Network kplatform-local"
    assert local["credential"] is None and local["implementation_status"] == "available"
    assert local["identity_fields"] == ["docker_host", "network", "subnet"]

    own(local["id"], "dev-b")
    own(local["id"], "dev-a", provisioned=False)
    detail = get(client, local["id"])
    assert detail["status"] == "connected" and detail["status_code"] is None
    assert detail["status_message"] == "Docker 29.0.0 on FakeOS" and detail["last_validated_at"]
    assert detail["validated_identity"] == {"engine_id": "FAKE:ENGINE:0001"}
    assert detail["validation"]["status"] == "succeeded" and detail["validation"]["finished_at"]
    assert detail["machine_count"] == 2
    assert [(m["name"], m["provisioned"]) for m in detail["machines"]] == [("dev-a", False), ("dev-b", True)]

    pinned = proxmox_connection(client, tls_fingerprint=":".join(["AB"] * 32))
    assert pinned["implementation_status"] == "preview" and pinned["provider_name"] == "Proxmox VE"
    assert (pinned["tls_mode"], pinned["tls_detail"]) == ("pinned", "SHA-256 " + ":".join(["AB"] * 32))
    assert pinned["endpoint"] == "https://pve.lab:8006/ (node pve1)"
    assert pinned["credential"]["kind"] == "proxmox_api_token" and pinned["credential"]["name"].startswith("pve-")

    listed = {c["id"]: c for c in client.get(f"{API}/provider-connections").json()}
    assert listed[local["id"]]["machine_count"] == 2 and listed[local["id"]]["machines"] is None
    assert listed[pinned["id"]]["validation"]["status"] == "succeeded"
    # The credential is named, never revealed.
    assert TOKEN_SECRET not in client.get(f"{API}/provider-connections").text
    assert TOKEN_SECRET not in client.get(f"{API}/provider-connections/{pinned['id']}").text


def test_every_provider_summarizes_its_endpoint_and_tls_and_declares_real_identity_fields() -> None:
    def summary(provider: ProviderType, config: dict[str, Any]) -> tuple[str | None, str, str | None]:
        cls = provider_registry.get_class(provider)
        s = cls.connection_summary(provider_registry.validate_config(provider, config))
        return s.endpoint, s.tls_mode, s.tls_detail

    assert summary(ProviderType.LOCAL, {"docker_host": "unix:///var/run/docker.sock", "subnet": "172.30.1.0/24"}) == (
        "unix:///var/run/docker.sock",
        "local_socket",
        "Network kplatform-local, subnet 172.30.1.0/24",
    )
    assert summary(ProviderType.PROXMOX, PROXMOX)[1:] == ("system_trust", None)
    ca = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----"
    assert summary(ProviderType.PROXMOX, {**PROXMOX, "ca_certificate": ca})[1:] == (
        "ca_bundle",
        "Supplied CA certificate",
    )
    # A pin replaces chain validation, so it wins over a CA bundle.
    both = {**PROXMOX, "ca_certificate": ca, "tls_fingerprint": ":".join(["CD"] * 32)}
    assert summary(ProviderType.PROXMOX, both)[1] == "pinned"
    aws = summary(ProviderType.AWS, {"access_key_id": "AKIAIOSFODNN7EXAMPLE", "region": "eu-west-1"})
    assert aws == ("AWS eu-west-1 (ec2.eu-west-1.amazonaws.com)", "system_trust", None)
    azure = summary(ProviderType.AZURE, {"tenant_id": TENANT, "client_id": CLIENT, "subscription_id": SUB})
    assert azure[0] == f"Azure subscription {SUB} (management.azure.com)" and azure[1] == "system_trust"
    gcp = summary(ProviderType.GCP, {"project_id": "lab-project"})
    assert gcp == ("Google Cloud project lab-project (compute.googleapis.com)", "system_trust", None)
    vsphere = {"server": "vc.lab", "username": "administrator@vsphere.local", "datacenter": "dc1"}
    assert summary(ProviderType.VSPHERE, vsphere)[1] == "system_trust"
    assert summary(ProviderType.VSPHERE, {**vsphere, "verify_tls": False})[1:] == (
        "not_verified",
        "verify_tls is off: the vCenter certificate is not checked",
    )

    for cls in provider_registry.all():
        assert set(cls.identity_fields) <= set(cls.config_model.model_fields), cls.provider_type
        if cls.provider_type is not ProviderType.SSH:
            assert cls.identity_fields, f"{cls.provider_type} declares no identity fields"


# ---- 08b: validation is explicit, explained and secret-free ---------------------------


def test_validation_failures_say_why_and_never_contain_the_secret(client: TestClient, pve: FakeProxmox) -> None:
    refused = proxmox_connection(client, secret="99999999-8888-7777-6666-555555555555")
    refused = get(client, refused["id"])
    assert (refused["status"], refused["status_code"]) == ("error", "auth_failed")
    assert refused["validation"]["status"] == "failed" and refused["last_validated_at"]

    offline = get(client, proxmox_connection(client, node="pve2")["id"])
    assert (offline["status_code"], offline["status_message"]) == ("rejected", "Node 'pve2' is offline")

    connection = proxmox_connection(client)
    assert get(client, connection["id"])["status"] == "connected"

    def failing(error: Exception) -> Any:
        def send(request: HttpRequest, tls: TlsPolicy) -> HttpResponse:
            raise error

        return send

    http.set_transport(failing(ProviderTlsError("TLS verification failed for https://pve.lab:8006/api2/json/version")))
    operation = validate(client, connection["id"])
    assert operation["status"] == "failed" and operation["error"]["code"] == "tls_failed"
    assert get(client, connection["id"])["status_code"] == "tls_failed"

    http.set_transport(failing(ProviderUnreachableError("Cannot reach https://pve.lab:8006/api2/json/version")))
    assert get(client, connection["id"])["status_code"] == "tls_failed"  # nothing changes without a run
    validate(client, connection["id"])
    unreachable = get(client, connection["id"])
    assert unreachable["status_code"] == "unreachable" and "Cannot reach" in unreachable["status_message"]

    # A provider that quotes the request (and so the token) in its error text.
    def echo(request: HttpRequest, tls: TlsPolicy) -> HttpResponse:
        return HttpResponse(500, {}, f'{{"errors": "bad token {TOKEN_SECRET}"}}'.encode())

    http.set_transport(echo)
    echoed = validate(client, connection["id"])
    stored = get(client, connection["id"])
    assert stored["status_code"] == "failed"
    logs = client.get(f"{API}/operations/{echoed['id']}/logs").text
    for text in (stored["status_message"], str(echoed["error"]), str(echoed["result"]), logs):
        assert TOKEN_SECRET not in text

    # Explicit and repeatable: every run is its own operation, and the latest one is shown.
    http.set_transport(pve)
    again = validate(client, connection["id"])
    assert again["status"] == "succeeded"
    restored = get(client, connection["id"])
    assert (restored["status"], restored["status_code"]) == ("connected", None)
    assert restored["validation"]["operation_id"] == again["id"]
    runs = client.get(f"{API}/operations", params={"type": "provider.validate", "limit": 50}).json()["items"]
    assert len([r for r in runs if r["target_id"] == connection["id"]]) == 5


def test_cloud_validation_failures_are_explained(client: TestClient, transport: list[Any]) -> None:
    transport.append(azure_api)
    secret = credential(client, "azure-sp", "azure_service_principal", "wrong")
    response = client.post(
        f"{API}/provider-connections",
        json={
            "name": "Azure lab",
            "provider_type": "azure",
            "config": {"tenant_id": TENANT, "client_id": CLIENT, "subscription_id": SUB},
            "credential_id": secret,
        },
    )
    azure = get(client, response.json()["connection"]["id"])
    assert (azure["status"], azure["status_code"]) == ("error", "auth_failed")
    assert "AADSTS7000215" in azure["status_message"]

    transport.clear()
    transport.append(aws_api)
    aws = get(client, aws_connection(client)["id"])
    assert (aws["status"], aws["validated_identity"]) == ("connected", {"account": "123456789012"})
    assert AWS_SECRET not in str(aws)


# ---- 08c: identity, re-validation and delete -------------------------------------------


def test_identity_cannot_change_while_the_connection_owns_machines(
    client: TestClient, engine: FakeDocker, pve: FakeProxmox
) -> None:
    local = local_connection(client)
    machine = own(local["id"], "dev-1")
    refused = client.put(f"{API}/provider-connections/{local['id']}", json={"config": {"network": "other-net"}})
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["details"] == {"reason": "identity_change", "fields": ["network"], "machines": ["dev-1"]}
    assert "Create a separate connection" in error["message"]
    assert get(client, local["id"])["config"]["network"] == "kplatform-local"

    # Not an identity field: allowed, and validated again.
    allowed = client.put(f"{API}/provider-connections/{local['id']}", json={"config": {"enforce_resources": False}})
    assert allowed.status_code == 200 and allowed.json()["operation"]["type"] == "provider.validate"
    assert allowed.json()["connection"]["status"] == "connected"

    proxmox = proxmox_connection(client)
    own(proxmox["id"], "vm-1")
    moved = client.put(f"{API}/provider-connections/{proxmox['id']}", json={"config": {**PROXMOX, "node": "pve2"}})
    assert moved.status_code == 409 and moved.json()["error"]["details"]["fields"] == ["node"]
    # Rotating to a new token ID is not an identity change.
    rotated = client.put(
        f"{API}/provider-connections/{proxmox['id']}",
        json={"config": {**PROXMOX, "token_id": "platform@pve!kplatform2"}},
    )
    assert rotated.status_code == 200

    # Without machines the change is allowed; the recorded identity starts over.
    forget(machine)
    changed = client.put(f"{API}/provider-connections/{local['id']}", json={"config": {"network": "other-net"}})
    assert changed.status_code == 200, changed.text
    assert changed.json()["connection"]["validated_identity"] == {"engine_id": "FAKE:ENGINE:0001"}
    with get_session_factory()() as session:
        event = session.scalars(
            select(AuditEvent)
            .where(AuditEvent.action == "provider_connection.update", AuditEvent.resource_id == local["id"])
            .order_by(AuditEvent.occurred_at.desc())
        ).first()
        assert event is not None
        assert event.details["identity"] == {"network": {"from": "kplatform-local", "to": "other-net"}}


def test_provisioning_needs_a_passing_validation(
    client: TestClient, engine: FakeDocker, pve: FakeProxmox, ssh_key_credential: str
) -> None:
    body = {"names": ["vm-1"], "cpu_cores": 2, "memory_mb": 2048, "disk_gb": 20, "credential_id": ssh_key_credential}
    failed = proxmox_connection(client, secret="99999999-8888-7777-6666-555555555555")
    refused = client.post(f"{API}/provider-connections/{failed['id']}/machines", json=body)
    assert refused.status_code == 409 and refused.json()["error"]["details"]["reason"] == "not_validated"

    local = local_connection(client)
    with get_session_factory()() as session:
        row = session.get(ProviderConnection, uuid.UUID(local["id"]))
        assert row is not None
        row.status = "unknown"  # type: ignore[assignment]  # as right after a change, before validation ends
        session.commit()
    waiting = client.post(f"{API}/provider-connections/{local['id']}/machines", json=body)
    assert waiting.status_code == 409 and "has not passed validation" in waiting.json()["error"]["message"]


def test_validation_that_reaches_another_engine_or_account_does_not_adopt_it(
    client: TestClient, engine: FakeDocker, transport: list[Any]
) -> None:
    local = local_connection(client)
    own(local["id"], "dev-1")
    engine.engine_id = "FAKE:ENGINE:0002"  # docker_host now leads to a different daemon
    operation = validate(client, local["id"])
    assert operation["status"] == "failed" and operation["error"]["code"] == "identity_changed"
    stored = get(client, local["id"])
    assert (stored["status"], stored["status_code"]) == ("error", "identity_changed")
    assert "engine_id FAKE:ENGINE:0002 (its machines belong to engine_id FAKE:ENGINE:0001)" in stored["status_message"]
    assert stored["validated_identity"] == {"engine_id": "FAKE:ENGINE:0001"}
    engine.engine_id = "FAKE:ENGINE:0001"
    assert validate(client, local["id"])["status"] == "succeeded"

    # A credential swap that reaches another AWS account, while the connection owns machines.
    account = {"id": "123456789012"}

    def sts(request: HttpRequest) -> HttpResponse | None:
        response = aws_api(request)
        if response is not None and b"GetCallerIdentityResponse" in response.body:
            body = response.body.replace(b"123456789012", account["id"].encode())
            return HttpResponse(response.status, response.headers, body)
        return response

    transport.append(sts)
    aws = aws_connection(client)
    own(aws["id"], "web-1")
    account["id"] = "999999999999"
    other_key = credential(client, "aws-other", "aws_access_key", "AnotherSecretKeyForAnotherAccount000000")
    swapped = client.put(f"{API}/provider-connections/{aws['id']}", json={"credential_id": other_key})
    assert swapped.status_code == 200
    assert swapped.json()["operation"]["error"]["code"] == "identity_changed"
    assert get(client, aws["id"])["validated_identity"] == {"account": "123456789012"}


def test_delete_is_refused_with_the_reason(client: TestClient, engine: FakeDocker) -> None:
    local = local_connection(client)
    machines = [own(local["id"], f"dev-{n}") for n in range(1, 8)]
    refused = client.delete(f"{API}/provider-connections/{local['id']}", params={"confirm": local["name"]})
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["details"]["reason"] == "machines_exist" and len(error["details"]["machines"]) == 7
    assert (
        "7 machine(s) still belong to 'Workstation' (dev-1, dev-2, dev-3, dev-4, dev-5 and 2 more)" in error["message"]
    )
    for machine in machines:
        forget(machine)

    # An operation still running on the connection is named.
    with get_session_factory()() as session:
        row = session.get(ProviderConnection, uuid.UUID(local["id"]))
        assert row is not None
        session.add(
            Operation(
                organization_id=row.organization_id,
                type="provider.discover",
                title="Discover machines on Workstation",
                status=OperationStatus.RUNNING,
                target_type="provider_connection",
                target_id=local["id"],
                target_name=local["name"],
                params={},
                requested_by_subject="test",
            )
        )
        session.commit()
    busy = client.delete(f"{API}/provider-connections/{local['id']}", params={"confirm": local["name"]})
    assert busy.status_code == 409 and busy.json()["error"]["details"]["reason"] == "operation_in_progress"
    assert '"Discover machines on Workstation" is running' in busy.json()["error"]["message"]
    with get_session_factory()() as session:
        for op in session.scalars(select(Operation).where(Operation.status == OperationStatus.RUNNING)):
            op.status = OperationStatus.SUCCEEDED
        session.commit()

    unconfirmed = client.delete(f"{API}/provider-connections/{local['id']}")
    assert unconfirmed.status_code == 428
    assert (
        client.delete(f"{API}/provider-connections/{local['id']}", params={"confirm": local["name"]}).status_code == 204
    )


# ---- 08d: discovery and import never adopt -----------------------------------------------


def test_import_uses_the_discovery_result_and_only_marked_machines_get_lifecycle_control(
    client: TestClient, pve: FakeProxmox, fleet: FakeCluster, ssh_key_credential: str
) -> None:
    pve.vms[120] = Vm(120, "foreign", status="running", config={"name": "foreign"})
    pve.vms[121] = Vm(121, "ours", status="running", config={"name": "ours", "tags": "kplatform"})
    connection = proxmox_connection(client)
    # SSH goes to the fake fleet's hosts, so the inspection that follows an import is quick.
    body = {
        "external_id": "pve1/120",
        "name": "foreign",
        "host": "127.0.0.1",
        "port": 40022,
        "credential_id": ssh_key_credential,
    }

    before = client.post(f"{API}/provider-connections/{connection['id']}/import", json=body)
    assert before.status_code == 409 and before.json()["error"]["details"]["reason"] == "not_discovered"

    discovered = client.post(f"{API}/provider-connections/{connection['id']}/discover").json()
    found = {m["external_id"]: m["managed"] for m in discovered["result"]["machines"]}
    assert found == {"pve1/120": False, "pve1/121": True}
    assert discovered["result"]["identity"] == {"api_url": "https://pve.lab:8006/", "node": "pve1"}

    unknown = client.post(
        f"{API}/provider-connections/{connection['id']}/import", json={**body, "external_id": "pve1/999"}
    )
    assert unknown.status_code == 409 and "was not in the latest discovery" in unknown.json()["error"]["message"]

    imported = client.post(f"{API}/provider-connections/{connection['id']}/import", json=body)
    assert imported.status_code == 201, imported.text
    machine = imported.json()["machine"]
    assert machine["provisioned"] is False  # no marker: inspected and used over SSH only
    power = client.post(f"{API}/machines/{machine['id']}/power", json={"action": "stop"})
    assert power.status_code == 409 and power.json()["error"]["details"]["reason"] == "not_platform_owned"
    destroy = client.post(f"{API}/machines/{machine['id']}/destroy", params={"confirm": "foreign"})
    assert destroy.status_code == 409
    assert {vm: pve.vms[vm].status for vm in (120, 121)} == {120: "running", 121: "running"}

    ours = client.post(
        f"{API}/provider-connections/{connection['id']}/import",
        json={**body, "external_id": "pve1/121", "name": "ours", "port": 40024},
    )
    assert ours.status_code == 201 and ours.json()["machine"]["provisioned"] is True
    with get_session_factory()() as session:
        event = session.scalars(select(AuditEvent).where(AuditEvent.action == "machine.import")).all()
        assert sorted(e.details["ownership_marker"] for e in event) == [False, True]


def test_a_discovery_from_before_an_identity_change_cannot_be_imported(
    client: TestClient, engine: FakeDocker, ssh_key_credential: str
) -> None:
    local = local_connection(client)
    engine.add_container(
        "kplatform-dev-1",
        {"io.kplatform.local-node": "true", "io.kplatform.network": "kplatform-local"},
        network="kplatform-local",
    )
    discovered = client.post(f"{API}/provider-connections/{local['id']}/discover").json()
    assert [m["external_id"] for m in discovered["result"]["machines"]] == ["kplatform-dev-1"]
    assert (
        client.put(f"{API}/provider-connections/{local['id']}", json={"config": {"network": "other"}}).status_code
        == 200
    )
    stale = client.post(
        f"{API}/provider-connections/{local['id']}/import",
        json={
            "external_id": "kplatform-dev-1",
            "name": "dev-1",
            "host": "127.0.0.1",
            "credential_id": ssh_key_credential,
        },
    )
    assert stale.status_code == 409
    assert "made with the connection's current endpoint and account" in stale.json()["error"]["message"]
