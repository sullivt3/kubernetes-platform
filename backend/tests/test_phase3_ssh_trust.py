"""Phase 3 Step 3: SSH trust.

- Registration accepts an optional expected fingerprint; a mismatch is refused during key
  exchange, before any credential is sent, and nothing is pinned.
- Without one, trust on first use pins the key and records how and when.
- A changed key and a refused login are their own states; the monitor, inspections, address
  moves and retries never trust a new key.
- Re-trust names the exact new fingerprint, needs the machine name, and is audited with the old
  and new fingerprints.

The API tests use the fake hosts (which check keys before counting a login, like SSH). The last
tests drive the real paramiko executor against an in-process SSH server.
"""

from __future__ import annotations

import io
import socketserver
import threading
import time
import uuid
from collections.abc import Iterator

import paramiko
import pytest
from fastapi.testclient import TestClient

from app.core.secrets import get_secret_store
from app.db.session import get_session_factory
from app.modules.infrastructure import health
from app.modules.infrastructure.host_access import (
    HostAuthenticationError,
    HostEndpoint,
    HostKeyMismatchError,
    normalize_fingerprint,
)
from app.modules.infrastructure.ssh import SshAuth, SshHostExecutor, host_key_from
from tests.fake_hosts import FakeCluster, host_key
from tests.test_cluster_lifecycle import API, ssh_credential
from tests.test_cluster_lifecycle import fleet as fleet
from tests.test_cluster_lifecycle import machines as machines


def _register(client: TestClient, credential_id: str, fingerprint: str | None = None, name: str = "cp-1") -> dict:
    body = {"name": name, "host": "10.0.0.11", "credential_id": credential_id}
    if fingerprint is not None:
        body["host_key_fingerprint"] = fingerprint
    response = client.post(f"{API}/machines", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _machine(client: TestClient, machine_id: str) -> dict:
    return client.get(f"{API}/machines/{machine_id}").json()


def _audit(client: TestClient, action: str) -> list[dict]:
    return [
        e for e in client.get(f"{API}/audit-events", params={"limit": 200}).json()["items"] if e["action"] == action
    ]


# --- 02a: optional expected fingerprint -------------------------------------------------------


def test_registration_with_the_expected_fingerprint_is_verified(client: TestClient, fleet: FakeCluster) -> None:
    created = _register(client, ssh_credential(client), "sha256:cp1=")  # normalized like ssh-keygen output
    assert created["operation"]["status"] == "succeeded", created["operation"]
    machine = _machine(client, created["machine"]["id"])
    assert machine["host_key_fingerprint"] == "SHA256:cp1"
    assert machine["host_key_trust"] == "verified" and machine["host_key_trusted_at"]
    assert machine["host_key_expected_fingerprint"] is None
    assert _audit(client, "machine.register")[0]["details"]["expected_fingerprint"] == "SHA256:cp1"


def test_fingerprint_mismatch_is_refused_before_any_credential_is_used(client: TestClient, fleet: FakeCluster) -> None:
    cp = fleet.hosts["10.0.0.11:22"]
    created = _register(client, ssh_credential(client), "SHA256:someoneElse")
    operation = created["operation"]
    assert operation["status"] == "failed" and operation["error"]["code"] == "host_key_unexpected", operation
    machine = _machine(client, created["machine"]["id"])
    assert machine["host_key_fingerprint"] is None and machine["host_key_trust"] is None
    assert machine["host_key_presented_fingerprint"] == "SHA256:cp1" and machine["host_key_presented_at"]
    assert machine["lifecycle_state"] == "error"
    assert cp.auth_attempts == 0

    # A plain re-inspection keeps the expectation: still refused, still no login.
    again = client.post(f"{API}/machines/{machine['id']}/inspect", json={}).json()
    assert again["status"] == "failed" and again["error"]["code"] == "host_key_unexpected"
    assert cp.auth_attempts == 0
    # The monitor never establishes first trust either.
    assert health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(machine["id"])) == "unknown"
    assert cp.auth_attempts == 0 and _machine(client, machine["id"])["host_key_fingerprint"] is None


@pytest.mark.parametrize("value", ["MD5:16:27:ac", "cp1", "SHA256:", "SHA256:has spaces", "SHA256:" + "A" * 90])
def test_invalid_fingerprints_are_rejected(client: TestClient, fleet: FakeCluster, value: str) -> None:
    credential_id = ssh_credential(client)
    response = client.post(
        f"{API}/machines",
        json={"name": "cp-1", "host": "10.0.0.11", "credential_id": credential_id, "host_key_fingerprint": value},
    )
    assert response.status_code == 422, response.text
    assert client.get(f"{API}/machines").json() == []


def test_normalize_fingerprint_accepts_ssh_keygen_forms() -> None:
    assert normalize_fingerprint(" SHA256:AbC+/9= ") == "SHA256:AbC+/9"
    assert normalize_fingerprint("sha256:AbC") == "SHA256:AbC"


# --- 02b: trust on first use --------------------------------------------------------------------


def test_first_use_pins_the_key_and_records_how_and_when(client: TestClient, machines: dict[str, str]) -> None:
    machine = _machine(client, machines["cp-1"])
    assert machine["host_key_fingerprint"] == "SHA256:cp1" and machine["host_key_type"] == "ssh-ed25519"
    assert machine["host_key_trust"] == "first_use" and machine["host_key_trusted_at"]
    assert machine["host_key_presented_fingerprint"] is None


# --- 02c: a changed key and a refused login are their own states; nothing trusts silently ---------


def test_changed_key_is_its_own_state_and_is_never_trusted(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster
) -> None:
    host = fleet.hosts["10.0.0.11:22"]
    host.host_key = host_key("rebuilt")
    mid = machines["cp-1"]
    logins = host.auth_attempts

    assert health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(mid)) == "host_key_changed"
    machine = _machine(client, mid)
    assert machine["connectivity_status"] == "host_key_changed"
    assert machine["host_key_presented_fingerprint"] == "SHA256:rebuilt"
    assert machine["host_key_fingerprint"] == "SHA256:cp1" and machine["host_key_trust"] == "first_use"

    # An ordinary inspection (with its retries) refuses the key and records it again.
    operation = client.post(f"{API}/machines/{mid}/inspect", json={}).json()
    assert operation["status"] == "failed" and operation["error"]["code"] == "host_key_mismatch"
    machine = _machine(client, mid)
    assert machine["host_key_fingerprint"] == "SHA256:cp1"
    assert machine["connectivity_status"] == "host_key_changed"
    assert host.auth_attempts == logins  # the changed server never saw a login

    # Once the pinned key answers again, the presented key is no longer reported.
    host.host_key = host_key("cp1")
    assert client.post(f"{API}/machines/{mid}/inspect", json={}).json()["status"] == "succeeded"
    machine = _machine(client, mid)
    assert machine["host_key_presented_fingerprint"] is None and machine["connectivity_status"] == "reachable"
    host.host_key = host_key("rebuilt")
    health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(mid))
    host.host_key = host_key("cp1")
    assert health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(mid)) == "reachable"
    assert _machine(client, mid)["host_key_presented_fingerprint"] is None


def test_refused_login_is_distinct_from_unreachable_and_key_change(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster
) -> None:
    fleet.hosts["10.0.0.12:22"].refuse_auth = True
    mid = machines["worker-1"]
    assert health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(mid)) == "auth_failed"
    assert _machine(client, mid)["connectivity_status"] == "auth_failed"
    operation = client.post(f"{API}/machines/{mid}/inspect", json={}).json()
    assert operation["status"] == "failed" and operation["error"]["code"] == "ssh_auth_failed"

    fleet.hosts["10.0.0.13:22"].reachable = False
    assert health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(machines["worker-2"])) == (
        "unreachable"
    )


def test_address_move_never_trusts_the_new_servers_key(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster
) -> None:
    from tests.fake_hosts import FakeHost

    other = fleet.add("10.0.0.21:22", FakeHost("other", "10.0.0.21", host_key("other-server")))
    data = client.patch(f"{API}/machines/{machines['cp-1']}/address", json={"host": "10.0.0.21"}).json()
    assert data["operation"]["error"]["code"] == "host_key_mismatch"
    machine = _machine(client, machines["cp-1"])
    assert machine["host_key_fingerprint"] == "SHA256:cp1"
    assert machine["host_key_presented_fingerprint"] == "SHA256:other-server"
    assert other.auth_attempts == 0


# --- 02d: re-trust is confirmed, fingerprint-bound and audited -----------------------------------


def test_retrust_names_the_exact_key_and_is_audited(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster
) -> None:
    host = fleet.hosts["10.0.0.11:22"]
    host.host_key = host_key("rebuilt")
    mid = machines["cp-1"]
    client.post(f"{API}/machines/{mid}/inspect", json={})  # records the presented key
    url = f"{API}/machines/{mid}/inspect"

    missing = client.post(url, json={"accept_new_host_key": True}, params={"confirm": "cp-1"})
    assert missing.status_code == 422
    assert missing.json()["error"]["details"]["presented_fingerprint"] == "SHA256:rebuilt"
    same = client.post(
        url, json={"accept_new_host_key": True, "host_key_fingerprint": "SHA256:cp1"}, params={"confirm": "cp-1"}
    )
    assert same.status_code == 422
    unconfirmed = client.post(url, json={"accept_new_host_key": True, "host_key_fingerprint": "SHA256:rebuilt"})
    assert unconfirmed.status_code == 428

    # Confirming a different key than the server presents trusts nothing (also on retries).
    logins = host.auth_attempts
    wrong = client.post(
        url, json={"accept_new_host_key": True, "host_key_fingerprint": "SHA256:attacker"}, params={"confirm": "cp-1"}
    ).json()
    assert wrong["status"] == "failed" and wrong["error"]["code"] == "host_key_unexpected"
    assert _machine(client, mid)["host_key_fingerprint"] == "SHA256:cp1"
    assert host.auth_attempts == logins

    accepted = client.post(
        url, json={"accept_new_host_key": True, "host_key_fingerprint": "SHA256:rebuilt"}, params={"confirm": "cp-1"}
    ).json()
    assert accepted["status"] == "succeeded", accepted
    machine = _machine(client, mid)
    assert machine["host_key_fingerprint"] == "SHA256:rebuilt"
    assert machine["host_key_trust"] == "retrusted" and machine["host_key_trusted_at"]
    assert machine["host_key_presented_fingerprint"] is None
    assert machine["connectivity_status"] == "reachable"

    requested = _audit(client, "machine.host_key.retrust_requested")
    assert [(e["details"]["previous_fingerprint"], e["details"]["new_fingerprint"]) for e in requested] == [
        ("SHA256:cp1", "SHA256:rebuilt"),
        ("SHA256:cp1", "SHA256:attacker"),
    ]
    assert all(e["details"]["presented_fingerprint"] == "SHA256:rebuilt" for e in requested)
    (pinned,) = _audit(client, "machine.host_key.retrusted")
    assert pinned["details"]["previous_fingerprint"] == "SHA256:cp1"
    assert pinned["details"]["new_fingerprint"] == "SHA256:rebuilt"
    assert pinned["actor_subject"] == requested[0]["actor_subject"]


# --- The real paramiko executor: key checks happen before authentication --------------------------


@pytest.fixture
def ssh_server() -> Iterator[dict]:
    state: dict = {"auth_attempts": 0, "accept": True, "host_key": paramiko.ECDSAKey.generate(), "transports": []}

    class Server(paramiko.ServerInterface):
        def check_auth_publickey(self, username, key):
            state["auth_attempts"] += 1
            return paramiko.AUTH_SUCCESSFUL if state["accept"] else paramiko.AUTH_FAILED

        def check_auth_password(self, username, password):
            state["auth_attempts"] += 1
            return paramiko.AUTH_FAILED

        def get_allowed_auths(self, username):
            return "publickey"

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            transport = paramiko.Transport(self.request)
            state["transports"].append(transport)
            transport.add_server_key(state["host_key"])
            try:
                transport.start_server(server=Server())
                end = time.monotonic() + 5
                while transport.is_active() and time.monotonic() < end:
                    time.sleep(0.02)
            except (OSError, EOFError, paramiko.SSHException):
                pass
            finally:
                transport.close()

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client_key = paramiko.ECDSAKey.generate()
    pem = io.StringIO()
    client_key.write_private_key(pem)
    state.update(port=server.server_address[1], auth=SshAuth(username="ops", private_key=pem.getvalue()))
    try:
        yield state
    finally:
        for transport in state["transports"]:
            transport.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _endpoint(state: dict, **kwargs) -> HostEndpoint:
    return HostEndpoint("127.0.0.1", state["port"], "ops", **kwargs)


def test_real_ssh_trust_on_first_use_and_expected_match(ssh_server: dict) -> None:
    presented = host_key_from(ssh_server["host_key"])
    with SshHostExecutor(_endpoint(ssh_server), ssh_server["auth"], connect_timeout=5) as executor:
        assert executor.observed_host_key == presented
    with SshHostExecutor(
        _endpoint(ssh_server, expected_fingerprint=presented.fingerprint), ssh_server["auth"], connect_timeout=5
    ) as executor:
        assert executor.observed_host_key == presented
    assert ssh_server["auth_attempts"] == 2


def test_real_ssh_refuses_unexpected_and_changed_keys_before_authenticating(ssh_server: dict) -> None:
    with pytest.raises(HostKeyMismatchError) as unexpected:
        SshHostExecutor(
            _endpoint(ssh_server, expected_fingerprint="SHA256:not-this-one"), ssh_server["auth"], connect_timeout=5
        )
    assert unexpected.value.observed == host_key_from(ssh_server["host_key"])
    pinned = host_key_from(paramiko.ECDSAKey.generate())
    with pytest.raises(HostKeyMismatchError):
        SshHostExecutor(_endpoint(ssh_server, host_key=pinned), ssh_server["auth"], connect_timeout=5)
    assert ssh_server["auth_attempts"] == 0


def test_real_ssh_refused_login_is_an_authentication_error(ssh_server: dict) -> None:
    ssh_server["accept"] = False
    with pytest.raises(HostAuthenticationError):
        SshHostExecutor(_endpoint(ssh_server), ssh_server["auth"], connect_timeout=5)
    assert ssh_server["auth_attempts"] >= 1


def test_real_ssh_rsa_host_key_uses_sha2_signatures(ssh_server: dict) -> None:
    ssh_server["host_key"] = paramiko.RSAKey.generate(2048)
    presented = host_key_from(ssh_server["host_key"])
    with SshHostExecutor(_endpoint(ssh_server), ssh_server["auth"], connect_timeout=5) as executor:
        transport = executor._client.get_transport()
        assert transport is not None and transport.host_key_type in ("rsa-sha2-512", "rsa-sha2-256")
    # A pinned RSA key also verifies with SHA-2 signatures (ssh-rsa/SHA-1 is disabled).
    with SshHostExecutor(_endpoint(ssh_server, host_key=presented), ssh_server["auth"], connect_timeout=5):
        pass
