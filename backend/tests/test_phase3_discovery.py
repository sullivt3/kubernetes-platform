"""Phase 3 Step 7: network discovery.

- 07a: every target has an outcome (SSH found, refused, timed out, unreachable, no SSH
  greeting, not probed); servers found carry the banner's OS hint and any inventory match;
  a scan that did not probe every target is partial.
- 07b: a cancelled scan stops within one round of probes and keeps the results so far.
- 07c: registering a found server is the normal registration; nothing is trusted from the scan.
- 07d: the bounds are published and enforced; scans are audited and limited per user.
- Inspection records only the machine's own addresses (no pod-network or bridge addresses).
"""

from __future__ import annotations

import os
import socket
import subprocess
import threading
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core.config import get_settings
from app.core.errors import ValidationFailedError
from app.db.session import get_session_factory
from app.modules.auditing.models import AuditEvent
from app.modules.infrastructure import discovery, facts
from app.modules.infrastructure.models import Machine
from app.orchestration.models import Operation, OperationStatus
from tests.fake_hosts import FakeCluster, FakeHost, host_key
from tests.test_cluster_lifecycle import API
from tests.test_cluster_lifecycle import fleet as fleet
from tests.test_cluster_lifecycle import machines as machines
from tests.test_identity import IdentityHarness
from tests.test_identity import identity as identity

DETECT = Path(facts.__file__).with_name("scripts") / "detect.sh"


def _server(payload: bytes | None) -> tuple[socket.socket, int]:
    """A local listener that sends ``payload`` (or nothing) to each connection."""
    server = socket.socket()
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(16)

    def serve() -> None:
        while True:
            try:
                conn, _ = server.accept()
            except OSError:
                return
            with conn:
                if payload:
                    conn.sendall(payload)
                else:
                    conn.recv(1)  # hold the connection open without a greeting

    threading.Thread(target=serve, daemon=True).start()
    return server, server.getsockname()[1]


@pytest.fixture
def ssh_server() -> Iterator[int]:
    server, port = _server(b"SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3\r\n")
    yield port
    server.close()


def closed_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


# ----------------------------------------------------------------------------- target parsing and bounds


def test_target_parsing() -> None:
    parse = lambda *r: discovery.parse_targets(list(r), allow_public=False)  # noqa: E731
    assert parse("10.0.0.0/30") == ["10.0.0.1", "10.0.0.2"]
    assert parse("10.0.0.10-12", "10.0.0.11", " 192.168.1.5 ") == [
        "10.0.0.10",
        "10.0.0.11",
        "10.0.0.12",
        "192.168.1.5",
    ]
    assert parse("10.0.0.7/32") == ["10.0.0.7"]
    assert parse("127.0.0.1", "169.254.1.1") == ["127.0.0.1", "169.254.1.1"]
    for bad in ("10.0.0.12-10", "10.0.0.1-300", "10.0.0", "host.example", "10.0.0.0/33"):
        with pytest.raises(ValidationFailedError, match="is not an IP address"):
            parse(bad)
    with pytest.raises(ValidationFailedError, match="too large"):
        parse("10.0.0.0/18")  # 16,384 addresses
    with pytest.raises(ValidationFailedError, match="public address"):
        parse("10.0.0.1", "8.8.8.8")
    assert discovery.parse_targets(["8.8.8.8"], allow_public=True) == ["8.8.8.8"]
    with pytest.raises(ValidationFailedError, match="No addresses"):
        parse(" ")


def test_limits_are_published(client: TestClient) -> None:
    limits = client.get(f"{API}/network-discovery/limits").json()
    assert limits == {
        "max_probes": 8192,
        "max_ranges": 32,
        "max_ports": 8,
        "default_ports": [22],
        "timeout_seconds": {"min": 0.2, "max": 10.0, "default": 1.5},
        "concurrency": get_settings().discovery_concurrency,
        "scans_per_user": 1,
        "public_ranges_allowed": False,
        "credentials_sent": False,
    }


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            {"ranges": ["10.0.0.0/20"], "ports": [22, 2222, 2200]},
            "4094 addresses on 3 port(s) make 12282 probes (max 8192)",
        ),
        ({"ranges": ["1.1.1.1"]}, "public address"),
        ({"ranges": [f"10.0.0.{i}" for i in range(33)]}, None),
        ({"ranges": ["10.0.0.1"], "ports": list(range(1, 10))}, None),
        ({"ranges": ["10.0.0.1"], "ports": [0]}, None),
        ({"ranges": ["10.0.0.1"], "timeout_seconds": 11}, None),
        ({"ranges": ["10.0.0.1"], "timeout_seconds": 0.1}, None),
    ],
)
def test_bounds_are_enforced(client: TestClient, body: dict[str, Any], message: str | None) -> None:
    response = client.post(f"{API}/network-discovery", json=body)
    assert response.status_code == 422, response.text
    if message:
        assert message in response.json()["error"]["message"]
    with get_session_factory()() as session:
        assert session.scalars(select(Operation).where(Operation.type == "network.discover")).all() == []


# ----------------------------------------------------------------------------- 07a every target has an outcome


def test_every_target_has_an_outcome(monkeypatch: pytest.MonkeyPatch, ssh_server: int) -> None:
    web, web_port = _server(b"HTTP/1.1 400 Bad Request\r\n\r\n")
    silent, silent_port = _server(None)
    refused = closed_port()
    real_connect = socket.create_connection

    def connect(address: tuple[str, int], timeout: float | None = None, **kwargs: Any) -> socket.socket:
        if address[0] == "10.9.0.1":
            raise TimeoutError("timed out")
        if address[0] == "10.9.0.2":
            raise OSError(65, "No route to host")
        return real_connect(address, timeout, **kwargs)

    monkeypatch.setattr(discovery.socket, "create_connection", connect)
    try:
        report = discovery.scan(
            ["127.0.0.1", "10.9.0.1", "10.9.0.2"], [ssh_server, web_port, silent_port, refused], timeout=0.5
        )
    finally:
        web.close()
        silent.close()
    assert [(h["address"], h["port"], h["os_hint"]) for h in report.hosts] == [("127.0.0.1", ssh_server, "Debian")]
    assert report.targets["refused"] == [f"127.0.0.1:{refused}"]
    assert report.targets["not_ssh"] == sorted([f"127.0.0.1:{web_port}", f"127.0.0.1:{silent_port}"])
    assert report.targets["timed_out"] == [f"10.9.0.1:{p}" for p in (ssh_server, web_port, silent_port, refused)]
    assert len(report.targets["unreachable"]) == 4
    assert report.targets["skipped"] == []
    assert report.complete and report.probed == report.total == 12
    assert report.counts == {"ssh": 1, "refused": 1, "timed_out": 4, "unreachable": 4, "not_ssh": 2, "skipped": 0}


def test_scan_result_matches_the_inventory(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster, ssh_server: int
) -> None:
    second, second_port = _server(b"SSH-2.0-OpenSSH_9.6p1 Ubuntu-3ubuntu13.5\r\n")

    def scan() -> dict[tuple[str, int], dict[str, Any]]:
        operation = client.post(
            f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server, second_port]}
        ).json()
        assert operation["status"] == "succeeded", operation
        result = operation["result"]
        assert result["complete"] is True and result["scanned"] == result["total"] == 2
        assert result["counts"]["ssh"] == len(result["hosts"]) == 2
        assert sum(result["counts"].values()) == result["total"]
        return {(h["address"], h["port"]): h for h in result["hosts"]}

    try:
        # worker-1 is known to have this address (an interface it reported), not this endpoint.
        with get_session_factory()() as session:
            worker = session.get(Machine, uuid.UUID(machines["worker-1"]))
            assert worker
            worker.addresses = [
                {"type": "primary", "address": "10.0.0.12"},
                {"type": "internal", "address": "127.0.0.1"},
            ]
            session.commit()
        found = scan()
        assert found[("127.0.0.1", ssh_server)]["inventory"] == {
            "machine_id": machines["worker-1"],
            "name": "worker-1",
            "match": "address",
        }
        assert found[("127.0.0.1", ssh_server)]["registered_as"] is None
        assert found[("127.0.0.1", second_port)]["os_hint"] == "Ubuntu"

        # cp-1 is registered at exactly one of the endpoints; the other port is only its address.
        with get_session_factory()() as session:
            worker = session.get(Machine, uuid.UUID(machines["worker-1"]))
            cp = session.get(Machine, uuid.UUID(machines["cp-1"]))
            assert cp and worker
            worker.addresses = [{"type": "primary", "address": "10.0.0.12"}]
            cp.ssh_host, cp.ssh_port, cp.external_id = "127.0.0.1", ssh_server, f"127.0.0.1:{ssh_server}"
            session.commit()
        found = scan()
    finally:
        second.close()
    cp_ref = {"machine_id": machines["cp-1"], "name": "cp-1"}
    assert found[("127.0.0.1", ssh_server)]["inventory"] == {**cp_ref, "match": "endpoint"}
    assert found[("127.0.0.1", ssh_server)]["registered_as"] == "cp-1"
    assert found[("127.0.0.1", ssh_server)]["os_hint"] == "Debian"
    assert found[("127.0.0.1", second_port)]["inventory"] == {**cp_ref, "match": "address"}
    assert found[("127.0.0.1", second_port)]["registered_as"] is None


# ----------------------------------------------------------------------------- 07b cancellation and partial results


def test_stop_request_ends_the_scan_within_one_round() -> None:
    calls: list[str] = []

    def stop() -> bool:
        return len(calls) >= 4

    original = discovery.probe_target

    def counted(address: str, port: int, timeout: float) -> tuple[str, discovery.ProbeResult | None]:
        calls.append(address)
        return discovery.REFUSED, None

    discovery.probe_target = counted  # type: ignore[assignment]
    try:
        report = discovery.scan([f"10.0.0.{i}" for i in range(1, 21)], [22], concurrency=4, should_stop=stop)
    finally:
        discovery.probe_target = original  # type: ignore[assignment]
    assert len(calls) == 4  # one round of four, then the stop request was seen
    assert not report.complete and (report.probed, report.total) == (4, 20)
    assert report.targets["skipped"] == [f"10.0.0.{i}:22" for i in range(5, 21)]


def test_cancelled_scan_keeps_the_results_so_far(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(get_settings(), "discovery_concurrency", 4)
    probed: list[str] = []

    def fake(address: str, port: int, timeout: float) -> tuple[str, discovery.ProbeResult | None]:
        probed.append(address)
        if len(probed) == 6:  # cancel arrives while the second round is in flight
            with get_session_factory()() as session:
                session.execute(
                    update(Operation)
                    .where(Operation.type == "network.discover")
                    .values(status=OperationStatus.CANCELLING, cancel_requested_at=Operation.created_at)
                )
                session.commit()
        if address == "10.0.0.2":
            return discovery.FOUND, discovery.ProbeResult(
                address, port, "SSH-2.0-OpenSSH_9.9", "Linux/Unix (OpenSSH)", None
            )
        return discovery.TIMED_OUT, None

    monkeypatch.setattr(discovery, "probe_target", fake)
    response = client.post(f"{API}/network-discovery", json={"ranges": ["10.0.0.1-40"]})
    operation = response.json()
    assert operation["status"] == "cancelled", operation
    result = operation["result"]
    assert (result["complete"], result["stopped"], result["scanned"], result["total"]) == (False, "cancelled", 8, 40)
    assert [h["address"] for h in result["hosts"]] == ["10.0.0.2"]
    assert len(result["targets"]["timed_out"]) == 7
    assert result["targets"]["skipped"][0] == "10.0.0.9:22" and len(result["targets"]["skipped"]) == 32
    assert len(probed) == 8  # nothing probed after the round in which cancel arrived
    logs = client.get(f"{API}/operations/{operation['id']}/logs").json()
    messages = [line["message"] for line in (logs["items"] if isinstance(logs, dict) else logs)]
    assert any("Stopped after 8/40 probes" in m for m in messages), messages


# ----------------------------------------------------------------------------- 07c registering from a result


def test_registering_a_found_server_trusts_nothing_from_the_scan(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster, ssh_server: int
) -> None:
    scan = client.post(f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server]}).json()
    [host] = scan["result"]["hosts"]
    # A scan reads only the greeting: no host key, fingerprint or credential is part of its result.
    assert set(host) == {"address", "port", "banner", "os_hint", "hostname", "inventory", "registered_as"}
    assert "key" not in str(scan["result"]).lower().replace("keep", "")
    # Registration from the result is the normal flow: here the address answers with the fleet's
    # fake server, so its key is pinned at first contact by the inspection, as for any machine.
    with get_session_factory()() as session:
        credential_id = str(session.get(Machine, uuid.UUID(machines["cp-1"])).access_credential_id)  # type: ignore[union-attr]
    fleet.add("10.0.0.31:22", FakeHost("found-1", "10.0.0.31", host_key("found1")))
    registered = client.post(
        f"{API}/machines",
        json={"name": "found-1", "host": "10.0.0.31", "port": 22, "username": "ops", "credential_id": credential_id},
    )
    assert registered.status_code == 201, registered.text
    machine = registered.json()["machine"]
    detail = client.get(f"{API}/machines/{machine['id']}").json()
    assert detail["host_key_trust"] == "first_use" and detail["host_key_expected_fingerprint"] is None


# ----------------------------------------------------------------------------- 07d audit and per-user limit


def test_scans_are_audited(client: TestClient, ssh_server: int) -> None:
    operation = client.post(
        f"{API}/network-discovery",
        json={"ranges": ["127.0.0.1", "10.0.0.0/30"], "ports": [ssh_server], "timeout_seconds": 0.5},
    ).json()
    with get_session_factory()() as session:
        event = session.scalars(select(AuditEvent).where(AuditEvent.action == "network.discover")).one()
    assert event.resource_name == "127.0.0.1, 10.0.0.0/30"
    assert event.details == {
        "ranges": ["127.0.0.1", "10.0.0.0/30"],
        "addresses": 3,
        "ports": [ssh_server],
        "probes": 3,
        "timeout_seconds": 0.5,
        "public_ranges_allowed": False,
    }
    assert operation["status"] == "succeeded"
    # Cancelling is audited too (as for every operation).
    with get_session_factory()() as session:
        session.execute(
            update(Operation).where(Operation.id == uuid.UUID(operation["id"])).values(status=OperationStatus.RUNNING)
        )
        session.commit()
    assert client.post(f"{API}/operations/{operation['id']}/cancel").status_code == 200
    with get_session_factory()() as session:
        assert session.scalars(select(AuditEvent).where(AuditEvent.action == "operation.cancel")).one()


def test_one_running_scan_per_user(client: TestClient, monkeypatch: pytest.MonkeyPatch, ssh_server: int) -> None:
    first = client.post(f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server]}).json()
    with get_session_factory()() as session:
        session.execute(
            update(Operation).where(Operation.id == uuid.UUID(first["id"])).values(status=OperationStatus.RUNNING)
        )
        session.commit()
    refused = client.post(f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server]})
    assert refused.status_code == 409
    error = refused.json()["error"]
    assert error["message"] == (
        f'You already have a scan running ("{first["title"]}"). Wait for it to finish or cancel it, '
        "then start another (limit: 1 running scan per user)."
    )
    assert error["details"] == {
        "reason": "scan_limit",
        "limit": 1,
        "operation_id": first["id"],
        "operation_title": first["title"],
    }
    # Another user's running scan does not count against this one.
    with get_session_factory()() as session:
        session.execute(
            update(Operation).where(Operation.id == uuid.UUID(first["id"])).values(requested_by_subject="someone-else")
        )
        session.commit()
    assert (
        client.post(f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server]}).status_code
        == 202
    )
    # The limit is a setting: with 2, one more of this user's scans may run, then no more.
    monkeypatch.setattr(get_settings(), "discovery_scans_per_user", 2)

    def scan() -> int:
        response = client.post(f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server]})
        if response.status_code == 202:  # scans finish at once in tests: hold this one as running
            with get_session_factory()() as session:
                session.execute(
                    update(Operation)
                    .where(Operation.id == uuid.UUID(response.json()["id"]))
                    .values(status=OperationStatus.RUNNING)
                )
                session.commit()
        return response.status_code

    assert scan() == 202  # this user now has one running
    assert scan() == 202  # and two
    refused = client.post(f"{API}/network-discovery", json={"ranges": ["127.0.0.1"], "ports": [ssh_server]})
    assert refused.status_code == 409
    assert "You already have 2 scans running" in refused.json()["error"]["message"]
    assert "(limit: 2 running scans per user)" in refused.json()["error"]["message"]


def test_viewers_read_scans_but_cannot_start_or_cancel_them(identity: IdentityHarness) -> None:
    identity.role("viewer")
    headers = {**identity.bearer(), "X-Organization-ID": str(identity.organization_id)}
    assert identity.client.get(f"{API}/network-discovery/limits", headers=headers).status_code == 200
    started = identity.client.post(f"{API}/network-discovery", headers=headers, json={"ranges": ["127.0.0.1"]})
    assert started.status_code == 403
    assert identity.client.post(f"{API}/operations/{uuid.uuid4()}/cancel", headers=headers).status_code == 403


# ----------------------------------------------------------------- inspection records only own addresses


IP_OUTPUT = """\
1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever preferred_lft forever
2: enp1s0    inet 192.168.18.11/24 brd 192.168.18.255 scope global dynamic enp1s0\\       valid_lft 85000sec
3: enp2s0    inet 10.20.0.5/24 brd 10.20.0.255 scope global enp2s0\\       valid_lft forever
4: br0    inet 192.168.50.2/24 scope global br0\\       valid_lft forever
5: tunl0@NONE    inet 10.244.12.0/32 scope global tunl0\\       valid_lft forever
6: vxlan.calico    inet 10.244.12.1/32 scope global vxlan.calico\\       valid_lft forever
7: cali1a2b3c@if3    inet 10.244.12.2/32 scope global cali1a2b3c\\       valid_lft forever
8: flannel.1    inet 10.42.0.0/32 scope global flannel.1\\       valid_lft forever
9: cni0    inet 10.42.0.1/24 scope global cni0\\       valid_lft forever
10: cilium_host@cilium_net    inet 10.0.0.77/32 scope global cilium_host\\       valid_lft forever
11: docker0    inet 172.17.0.1/16 scope global docker0\\       valid_lft forever
12: br-5f2a9c    inet 172.18.0.1/16 scope global br-5f2a9c\\       valid_lft forever
13: virbr0    inet 192.168.122.1/24 scope global virbr0\\       valid_lft forever
14: kube-ipvs0    inet 10.96.0.1/32 scope global kube-ipvs0\\       valid_lft forever
15: lxcbr0    inet 10.0.3.1/24 scope global lxcbr0\\       valid_lft forever
16: podman0    inet 10.88.0.1/16 scope global podman0\\       valid_lft forever
17: nodelocaldns    inet 169.254.25.10/32 scope global nodelocaldns\\       valid_lft forever
18: weave    inet 10.32.0.1/12 scope global weave\\       valid_lft forever
"""


def own_ipv4(tmp_path: Path, output: str) -> list[str]:
    """Run detect.sh's own_ipv4 function with a stub `ip` that prints ``output``."""
    text = DETECT.read_text()
    function = text[text.index("# BEGIN own_ipv4") : text.index("# END own_ipv4")]
    stub = tmp_path / "ip"
    stub.write_text("#!/bin/sh\ncat <<'EOF'\n" + output + "EOF\n")
    stub.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c", function + "\nown_ipv4"],
        env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    return result.stdout.split()


def test_inspection_records_only_the_machines_own_addresses(tmp_path: Path) -> None:
    # The real command asks `ip` for global-scope addresses only; the stub is given just those lines.
    global_only = "\n".join(line for line in IP_OUTPUT.splitlines() if "scope global" in line) + "\n"
    addresses = own_ipv4(tmp_path, global_only)
    # The real interfaces, including a plain Linux bridge (br0) that carries the host's own address.
    assert addresses == ["192.168.18.11", "10.20.0.5", "192.168.50.2"]
    _, _, recorded = facts.summarize({"primary_ip": "192.168.18.11", "all_ipv4": " ".join(addresses)})
    assert recorded == [
        {"type": "primary", "address": "192.168.18.11"},
        {"type": "internal", "address": "10.20.0.5"},
        {"type": "internal", "address": "192.168.50.2"},
    ]
    assert own_ipv4(tmp_path, "") == []
    assert "kv detect_version 3" in DETECT.read_text()
