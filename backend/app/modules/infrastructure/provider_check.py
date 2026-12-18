"""Compare machines with their provider and record what needs attention.

After a Docker or worker restart a Local Docker machine should come back with its fixed
address, published ports and SSH identity. This check asks the provider for each machine's
state and compares it with the inventory record: a missing machine, one that failed to start, a
changed address or a moved SSH or Kubernetes API endpoint is recorded on the machine
(``provider_problems``), with the time of the check. The SSH host key itself is checked by the
SSH monitor (a changed key shows as ``host_key_changed``), so it is not repeated here.

Two ways in: a background task every ``CHECK_INTERVAL_SECONDS`` for Local Docker connections
(cheap, local Docker API calls), and the ``provider.check`` operation ("Check machines") for any
provider that reports machine status. Neither changes anything at the provider.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import PlatformError
from app.core.secrets import SecretStore
from app.modules.credentials.service import CredentialService
from app.modules.infrastructure.models import Machine, MachineLifecycleState, PowerState, ProviderConnection
from app.modules.providers.base import InfrastructureProvider
from app.modules.providers.http import ProviderUnreachableError
from app.modules.providers.registry import provider_registry
from app.modules.providers.types import MachineRef, MachineStatus, ProviderCapability, ProviderType

log = logging.getLogger(__name__)

CHECK_INTERVAL_SECONDS = 60.0
# A machine on its way in or out is managed by its operation, not checked.
CHECKED_STATES = (MachineLifecycleState.READY, MachineLifecycleState.UNREACHABLE, MachineLifecycleState.ERROR)
PENDING_PREFIX = "pending:"
# Docker API calls of the background check fail fast instead of blocking the cycle.
BACKGROUND_TIMEOUT_SECONDS = 10
POWER = {"running": PowerState.RUNNING, "stopped": PowerState.STOPPED, "suspended": PowerState.SUSPENDED}


def problem(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def assess(machine: Machine, status: MachineStatus) -> list[dict[str, str]]:
    """What differs between the provider's view of the machine and the inventory record."""
    if not status.exists:
        return [
            problem(
                "missing",
                f"{machine.external_id} no longer exists at the provider. If it was removed outside the platform, "
                "remove the machine from the inventory; otherwise check the provider.",
            )
        ]
    problems = [p.model_dump() for p in status.problems]
    if status.power_state != "running":
        return problems  # a stopped machine publishes nothing; its endpoints are checked when it runs
    if status.ssh_endpoint and machine.ssh_host:
        now, recorded = (status.ssh_endpoint.host, status.ssh_endpoint.port), (machine.ssh_host, machine.ssh_port)
        if now != recorded:
            problems.append(
                problem(
                    "ssh_endpoint_changed",
                    f"SSH is now at {now[0]}:{now[1]}, but the platform reaches the machine at "
                    f"{recorded[0]}:{recorded[1]}. Update its address, or destroy and provision it again.",
                )
            )
    metadata = machine.provider_metadata or {}
    if status.kube_api_endpoint and metadata.get("kube_api_host"):
        now_api = (status.kube_api_endpoint.host, str(status.kube_api_endpoint.port))
        recorded_api = (str(metadata.get("kube_api_host")), str(metadata.get("kube_api_port")))
        if now_api != recorded_api:
            problems.append(
                problem(
                    "api_endpoint_changed",
                    f"The Kubernetes API port is now {now_api[0]}:{now_api[1]} instead of "
                    f"{recorded_api[0]}:{recorded_api[1]}; a cluster that uses this machine's API endpoint can no "
                    "longer reach it there.",
                )
            )
    return problems


def record(machine: Machine, status: MachineStatus | None, problems: list[dict[str, str]], now: datetime) -> None:
    machine.provider_checked_at = now
    machine.provider_problems = problems
    if status is not None and status.exists:
        machine.power_state = POWER.get(status.power_state, PowerState.UNKNOWN)
        machine.power_observed_at = now


def checked_machines(session: Session, connection_id: uuid.UUID) -> list[Machine]:
    return list(
        session.scalars(
            select(Machine)
            .where(
                Machine.provider_connection_id == connection_id,
                Machine.lifecycle_state.in_(CHECKED_STATES),
                ~Machine.external_id.startswith(PENDING_PREFIX),
            )
            .order_by(Machine.name)
        )
    )


def check_machines(
    provider: InfrastructureProvider, machines: Iterable[Machine], now: datetime
) -> dict[str, list[dict[str, str]]]:
    """Check each machine against the provider and record the result on it.

    The provider being unreachable is raised to the caller; any other error for one machine is
    recorded as that machine's problem.
    """
    results: dict[str, list[dict[str, str]]] = {}
    for machine in machines:
        try:
            status: MachineStatus | None = provider.get_status(MachineRef(external_id=machine.external_id))
        except ProviderUnreachableError:
            raise
        except PlatformError as exc:
            status, problems = (
                None,
                [problem("check_failed", f"The provider could not report this machine: {exc.message}")],
            )
        else:
            assert status is not None
            problems = assess(machine, status)
        record(machine, status, problems, now)
        results[machine.name] = problems
    return results


def open_provider(session: Session, store: SecretStore, connection: ProviderConnection) -> InfrastructureProvider:
    credential = (
        CredentialService(session, store).reveal(connection.organization_id, connection.credential_id)
        if connection.credential_id
        else None
    )
    return provider_registry.create(connection.provider_type, connection.config, credential)


def check_local_connections(session_factory: sessionmaker[Session], store: SecretStore) -> dict[str, Any]:
    """The background check: every Local Docker connection that has machines to check."""
    started = time.monotonic()
    counts = {"connections": 0, "machines": 0, "attention": 0, "unreachable": 0}
    with session_factory() as session:
        connection_ids = session.scalars(
            select(ProviderConnection.id).where(ProviderConnection.provider_type == ProviderType.LOCAL)
        ).all()
    for connection_id in connection_ids:
        if time.monotonic() - started > CHECK_INTERVAL_SECONDS / 2:
            break  # leave the rest to the next cycle rather than overlap it
        with session_factory() as session:
            connection = session.get(ProviderConnection, connection_id)
            machines = checked_machines(session, connection_id) if connection else []
            if not machines:
                continue
            counts["connections"] += 1
            now = datetime.now(UTC)
            try:
                provider = open_provider(session, store, connection)  # type: ignore[arg-type]
                provider.timeout = BACKGROUND_TIMEOUT_SECONDS  # type: ignore[attr-defined]
                try:
                    results = check_machines(provider, machines, now)
                finally:
                    provider.close()
            except ProviderUnreachableError as exc:
                counts["unreachable"] += 1
                unreachable = [
                    problem(
                        "provider_unreachable",
                        f"The Docker daemon could not be reached ({exc.message}); this machine's state at the "
                        "provider is unknown. Check that Docker is running on the host.",
                    )
                ]
                for machine in machines:
                    record(machine, None, unreachable, now)
                results = {m.name: unreachable for m in machines}
            except PlatformError as exc:
                log.warning("Provider check of connection %s failed: %s", connection_id, exc.message)
                session.rollback()
                continue
            session.commit()
            counts["machines"] += len(results)
            counts["attention"] += sum(1 for p in results.values() if p)
    return counts


def supports_status(connection: ProviderConnection) -> bool:
    return ProviderCapability.STATUS in provider_registry.get_class(connection.provider_type).capabilities
