"""Phase 3 Step 6: connectivity health, and the address/removal lifecycle.

05a probe result, time and source; 05b SSH liveness kept apart from power and lifecycle;
05c bounded probing measured with a 200-machine fixture fleet; 06b refusals that name their
reason; 06c removal changes only the platform record. The rest of 05d/06a/06d is covered by
the existing tests mapped in the Step 6 evidence.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.secrets import get_secret_store
from app.db.session import get_engine, get_session_factory
from app.modules.infrastructure import health
from app.modules.infrastructure.host_access import HostEndpoint, HostUnreachableError
from app.modules.infrastructure.models import (
    Machine,
    MachineConnectivity,
    MachineLifecycleState,
    PowerState,
)
from app.orchestration.celery_app import celery_app
from app.orchestration.models import Operation, OperationStatus
from tests.fake_hosts import FakeCluster, FakeHost
from tests.test_cluster_lifecycle import API, spec
from tests.test_cluster_lifecycle import fleet as fleet
from tests.test_cluster_lifecycle import machines as machines

FLEET_SIZE = 200


def probe(machine_id: str) -> str:
    return health.probe_machine(get_session_factory(), get_secret_store(), uuid.UUID(machine_id))


# ----------------------------------------------------------------------------- 05a source


def test_result_carries_time_and_source(client: TestClient, machines: dict[str, str], session: Session) -> None:
    url = f"{API}/machines/{machines['cp-1']}"
    registered = client.get(url).json()
    # Registration's inspection connected: an operation is the source, with its id.
    op_id = session.scalar(select(Operation.id).where(Operation.target_id == machines["cp-1"]))
    assert registered["connectivity_source"] == "operation"
    assert registered["connectivity_operation_id"] == str(op_id)
    assert registered["connectivity_checked_at"] is not None

    assert probe(machines["cp-1"]) == "reachable"
    probed = client.get(url).json()
    assert probed["connectivity_source"] == "monitor" and probed["connectivity_operation_id"] is None
    assert probed["connectivity_checked_at"] > registered["connectivity_checked_at"]

    inspected = client.post(f"{url}/inspect", json={}).json()
    again = client.get(url).json()
    assert again["connectivity_source"] == "operation" and again["connectivity_operation_id"] == inspected["id"]


def test_refused_login_and_changed_key_record_their_operation(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster
) -> None:
    fleet.hosts["10.0.0.12:22"].refuse_auth = True
    op = client.post(f"{API}/machines/{machines['worker-1']}/inspect", json={}).json()
    machine = client.get(f"{API}/machines/{machines['worker-1']}").json()
    assert machine["connectivity_status"] == "auth_failed"
    assert (machine["connectivity_source"], machine["connectivity_operation_id"]) == ("operation", op["id"])


def test_address_change_forgets_the_old_result_and_source(client: TestClient, machines: dict[str, str]) -> None:
    probe(machines["cp-1"])
    response = client.patch(f"{API}/machines/{machines['cp-1']}/address", json={"host": "10.0.0.99"})
    assert response.status_code == 200
    machine = client.get(f"{API}/machines/{machines['cp-1']}").json()
    # The new address's inspection failed (nothing there): no result from the old address remains.
    assert machine["connectivity_status"] == "unknown"
    assert machine["connectivity_source"] is None and machine["connectivity_checked_at"] is None


# ----------------------------------------------------------------------------- 05b separation


def test_probe_never_changes_power_or_lifecycle(
    client: TestClient, machines: dict[str, str], fleet: FakeCluster, session: Session
) -> None:
    machine = session.get(Machine, uuid.UUID(machines["worker-2"]))
    assert machine is not None
    observed = datetime(2026, 12, 1, tzinfo=UTC)
    machine.power_state, machine.power_observed_at = PowerState.STOPPED, observed
    session.commit()
    # Reachable over SSH while the provider last reported "stopped": both facts stay as observed.
    assert probe(machines["worker-2"]) == "reachable"
    session.expire_all()
    assert (machine.power_state, machine.power_observed_at) == (PowerState.STOPPED, observed)
    assert machine.lifecycle_state is MachineLifecycleState.READY
    # Unreachable does not change lifecycle or power either.
    del fleet.hosts["10.0.0.13:22"]
    assert probe(machines["worker-2"]) == "unreachable"
    session.expire_all()
    assert machine.lifecycle_state is MachineLifecycleState.READY
    assert (machine.power_state, machine.power_observed_at) == (PowerState.STOPPED, observed)
    body = client.get(f"{API}/machines/{machines['worker-2']}").json()
    assert (body["connectivity_status"], body["power_state"], body["lifecycle_state"]) == (
        "unreachable",
        "stopped",
        "ready",
    )


# ----------------------------------------------------------------------------- 05c bounded probing


class Instrumented:
    """Wraps the probe's SSH connect: per-host delays and failures, concurrency and pool peaks."""

    def __init__(self, delays: dict[str, float], offline: set[str]) -> None:
        self.delays, self.offline = delays, offline
        self.lock = threading.Lock()
        self.active = self.peak = self.pool_peak = 0
        self.order: list[str] = []
        self.finished: dict[str, float] = {}
        self.real = health.open_host

    def __call__(self, endpoint: HostEndpoint, auth: object, **kwargs: Any) -> Any:
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
            self.pool_peak = max(self.pool_peak, get_engine().pool.checkedout())  # type: ignore[attr-defined]
            self.order.append(endpoint.host)
        try:
            time.sleep(self.delays.get(endpoint.host, 0.01))
            if endpoint.host in self.offline:
                raise HostUnreachableError(f"Cannot connect to {endpoint.host}:22: timed out")
            return self.real(endpoint, auth, **kwargs)  # type: ignore[arg-type]
        finally:
            with self.lock:
                self.active -= 1
                self.finished[endpoint.host] = time.monotonic()


def add_fleet(session: Session, fleet: FakeCluster, template_id: str, size: int = FLEET_SIZE) -> list[str]:
    """Clone a registered machine into ``size`` machines, each with its own fake server."""
    template = session.get(Machine, uuid.UUID(template_id))
    assert template is not None
    key = fleet.hosts["10.0.0.11:22"].host_key
    hosts = []
    for i in range(size):
        host = f"10.2.{i // 200}.{i % 200 + 1}"
        session.add(
            Machine(
                organization_id=template.organization_id,
                project_id=template.project_id,
                name=f"fleet-{i:03d}",
                provider_connection_id=template.provider_connection_id,
                external_id=f"{host}:22",
                lifecycle_state=MachineLifecycleState.READY,
                ssh_host=host,
                ssh_port=22,
                ssh_username=template.ssh_username,
                access_credential_id=template.access_credential_id,
                host_key_type=template.host_key_type,
                host_key_data=template.host_key_data,
                host_key_fingerprint=template.host_key_fingerprint,
            )
        )
        fleet.add(f"{host}:22", FakeHost(f"fleet-{i:03d}", host, key))
        hosts.append(host)
    session.commit()
    return hosts


def run_cycle(**kwargs: Any) -> tuple[dict[str, int], float]:
    started = time.monotonic()
    counts = health.probe_machines(get_session_factory(), get_secret_store(), **kwargs)
    return counts, time.monotonic() - started


def test_fleet_of_200_is_bounded_and_measured(
    machines: dict[str, str], fleet: FakeCluster, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts = add_fleet(session, fleet, machines["cp-1"])
    # 20 offline hosts answer like a connect timeout (scaled from 5 s to 0.3 s); the rest in 10 ms.
    offline = set(hosts[::10])
    wrapper = Instrumented({h: 0.3 for h in offline}, offline)
    monkeypatch.setattr(health, "open_host", wrapper)
    concurrency = get_settings().machine_probe_concurrency
    counts, elapsed = run_cycle(budget_seconds=60)
    total = FLEET_SIZE + 3
    print(
        f"\n200-machine fixture fleet: {counts} in {elapsed:.2f}s, peak {wrapper.peak} probes, "
        f"peak {wrapper.pool_peak} pooled connections (pool {get_settings().database_pool_size})"
    )
    assert counts == {"reachable": total - len(offline), "unreachable": len(offline)}
    assert wrapper.peak == concurrency  # bounded, and the bound is used
    assert wrapper.pool_peak <= get_settings().database_pool_size  # never more than the pool's base size
    # Offline hosts only hold their own slot: the cycle takes about (work / concurrency), not the sum.
    serial = len(offline) * 0.3 + (total - len(offline)) * 0.01
    assert elapsed < serial  # parallel, not one after another
    with get_session_factory()() as db:
        states = dict(
            db.execute(select(Machine.ssh_host, Machine.connectivity_status).where(Machine.name.like("fleet-%"))).all()
        )
    assert {h for h, s in states.items() if s is MachineConnectivity.UNREACHABLE} == offline


def test_one_slow_host_does_not_delay_the_rest(
    machines: dict[str, str], fleet: FakeCluster, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts = add_fleet(session, fleet, machines["cp-1"], size=60)
    slow = hosts[0]
    wrapper = Instrumented({slow: 4.0}, set())
    monkeypatch.setattr(health, "open_host", wrapper)
    counts, elapsed = run_cycle(budget_seconds=60)
    assert counts == {"reachable": 63}
    others = [t for h, t in wrapper.finished.items() if h != slow]
    # Every other machine finished well before the slow one did.
    assert max(others) < wrapper.finished[slow] - 1.0
    assert elapsed < 4.0 + 2.0


def test_budget_defers_the_rest_and_next_cycle_takes_them_first(
    machines: dict[str, str], fleet: FakeCluster, session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    hosts = add_fleet(session, fleet, machines["cp-1"], size=60)
    wrapper = Instrumented({h: 0.1 for h in hosts}, set())
    monkeypatch.setattr(health, "open_host", wrapper)
    first, elapsed = run_cycle(budget_seconds=0.5)
    assert first.get("deferred", 0) > 0 and first["reachable"] + first["deferred"] == 63
    # The cycle ends within its budget plus at most one probe per slot (each ~0.1 s plus DB work).
    assert elapsed < 0.5 + 1.0
    probed_first = list(wrapper.order)
    wrapper.order.clear()
    second, _ = run_cycle(budget_seconds=60)
    assert second == {"reachable": 63}
    # Never-checked (deferred) machines go before the ones probed a moment ago.
    deferred_hosts = [h for h in hosts if h not in probed_first]
    assert set(wrapper.order[: len(deferred_hosts)]) == set(deferred_hosts)
    with get_session_factory()() as db:
        unchecked = db.scalars(select(Machine.id).where(Machine.connectivity_checked_at.is_(None))).all()
    assert unchecked == []


def test_operations_keep_database_capacity_during_a_cycle(
    client: TestClient,
    machines: dict[str, str],
    fleet: FakeCluster,
    session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hosts = add_fleet(session, fleet, machines["cp-1"], size=40)
    monkeypatch.setattr(health, "open_host", Instrumented({h: 0.5 for h in hosts}, set()))
    worker = threading.Thread(target=run_cycle, kwargs={"budget_seconds": 60})
    worker.start()
    time.sleep(0.3)  # the cycle is now holding its slots
    try:
        started = time.monotonic()
        response = client.post(f"{API}/machines/{machines['worker-1']}/inspect", json={})
        took = time.monotonic() - started
        assert response.status_code == 202 and response.json()["status"] == "succeeded"
        assert took < 5.0, took  # an operation runs alongside the cycle without waiting for it
    finally:
        worker.join()


def test_a_cycle_that_cannot_start_in_time_is_dropped() -> None:
    entry = celery_app.conf.beat_schedule["probe-machines"]
    interval = float(get_settings().machine_probe_interval_seconds)
    assert entry["schedule"] == interval and entry["options"]["expires"] == interval


def test_concurrency_never_exceeds_half_the_pool(monkeypatch: pytest.MonkeyPatch, machines: dict[str, str]) -> None:
    monkeypatch.setattr(get_settings(), "machine_probe_concurrency", 32)
    seen: list[int] = []
    real_pool = health.ThreadPoolExecutor

    def pool(max_workers: int) -> Any:
        seen.append(max_workers)
        return real_pool(max_workers=max_workers)

    monkeypatch.setattr(health, "ThreadPoolExecutor", pool)
    health.probe_machines(get_session_factory(), get_secret_store())
    assert seen == [min(3, get_settings().database_pool_size // 2)]


# ----------------------------------------------------------------------------- 06b refusals name the reason


def make_busy(session: Session, target_id: str) -> Operation:
    operation = session.scalars(select(Operation).where(Operation.target_id == target_id)).first()
    assert operation is not None
    operation.status = OperationStatus.RUNNING
    session.commit()
    return operation


def error(response: Any) -> dict[str, Any]:
    assert response.status_code == 409, response.text
    return dict(response.json()["error"])


@pytest.mark.parametrize(
    ("request_", "action"),
    [
        (lambda c, mid: c.patch(f"{API}/machines/{mid}/address", json={"host": "10.0.0.21"}), "change its address"),
        (lambda c, mid: c.delete(f"{API}/machines/{mid}", params={"confirm": "cp-1"}), "remove it"),
    ],
)
def test_busy_machine_refusal_names_the_operation(
    client: TestClient,
    machines: dict[str, str],
    session: Session,
    request_: Callable[[TestClient, str], Any],
    action: str,
) -> None:
    operation = make_busy(session, machines["cp-1"])
    body = error(request_(client, machines["cp-1"]))
    assert body["message"] == (
        f'Cannot {action} while "{operation.title}" is running on cp-1. '
        "Wait for it to finish, or cancel it, then try again."
    )
    assert body["details"] == {
        "reason": "operation_in_progress",
        "operation_id": str(operation.id),
        "operation_title": operation.title,
        "operation_status": "running",
    }
    assert client.get(f"{API}/machines/{machines['cp-1']}").json()["ssh_host"] == "10.0.0.11"


def test_busy_cluster_refusal_says_its_the_cluster(
    client: TestClient, machines: dict[str, str], session: Session
) -> None:
    created = client.post(f"{API}/clusters", json={"spec": spec(machines)}).json()
    operation = make_busy(session, created["cluster"]["id"])
    body = error(client.patch(f"{API}/machines/{machines['worker-1']}/address", json={"host": "10.0.0.22"}))
    assert f'"{operation.title}" is running on its cluster' in body["message"]
    assert body["details"]["operation_id"] == str(operation.id)


def test_cluster_member_removal_names_the_cluster(client: TestClient, machines: dict[str, str]) -> None:
    created = client.post(f"{API}/clusters", json={"spec": spec(machines)}).json()
    assert created["operation"]["status"] == "succeeded"
    body = error(client.delete(f"{API}/machines/{machines['worker-1']}", params={"confirm": "worker-1"}))
    assert body["message"] == (
        "worker-1 is a worker node of cluster 'prod', so it cannot be removed from the inventory. "
        "Remove the node from cluster 'prod' first, or delete the cluster."
    )
    assert body["details"] == {
        "reason": "cluster_member",
        "cluster_id": created["cluster"]["id"],
        "cluster_name": "prod",
        "role": "worker",
    }


def test_duplicate_address_refusal_names_the_reason(client: TestClient, machines: dict[str, str]) -> None:
    body = error(client.patch(f"{API}/machines/{machines['cp-1']}/address", json={"host": "10.0.0.12"}))
    assert body["details"] == {"reason": "address_in_use", "address": "10.0.0.12:22"}
    assert "one address can belong to only one machine" in body["message"]


# ----------------------------------------------------------------------------- 06c removal is record-only


def test_removal_never_contacts_the_host(client: TestClient, machines: dict[str, str], fleet: FakeCluster) -> None:
    host = fleet.hosts["10.0.0.11:22"]
    host.commands.clear()
    attempts, calls = host.auth_attempts, list(host.calls)
    response = client.delete(f"{API}/machines/{machines['cp-1']}", params={"confirm": "cp-1"})
    assert response.status_code == 204
    # Not a single connection, command or script: only the platform record is gone.
    assert host.commands == [] and host.auth_attempts == attempts and host.calls == calls
    assert client.get(f"{API}/machines/{machines['cp-1']}").status_code == 404
    events = client.get(f"{API}/audit-events", params={"limit": 50}).json()["items"]
    assert any(e["action"] == "machine.delete" and e["resource_name"] == "cp-1" for e in events)
