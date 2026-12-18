"""Workflows that drive infrastructure providers and network discovery.

provider.validate     check a provider connection and record its status
provider.discover     list the machines a provider knows about (read-only)
provider.check        compare the machines with the provider and record what needs attention
machine.provision     create a machine through its provider, wait for SSH, inspect it
machine.power         start / stop / reboot a provider-managed machine
machine.deprovision   destroy a platform-provisioned machine and drop it from the inventory
network.discover      probe address ranges for SSH servers

Provider calls block and are idempotent (see providers/base.py), so every step can
be retried or resumed after a worker crash.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import PlatformError
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.credentials.service import CredentialService
from app.modules.infrastructure import discovery
from app.modules.infrastructure.models import (
    ConnectionStatus,
    InspectionStatus,
    Machine,
    MachineLifecycleState,
    PowerState,
    ProviderConnection,
    ValidationFailure,
)
from app.modules.infrastructure.ssh import load_private_key
from app.modules.infrastructure.workflows import step_connect, step_inspect
from app.modules.providers.base import InfrastructureProvider
from app.modules.providers.http import ProviderApiError, ProviderAuthError, ProviderTlsError, ProviderUnreachableError
from app.modules.providers.registry import provider_registry
from app.modules.providers.types import (
    ConnectionCheckResult,
    DiscoveredMachine,
    MachineRef,
    MachineSpecRequest,
    NetworkConfigRequest,
    PowerAction,
)
from app.orchestration.context import StepContext
from app.orchestration.models import Operation, OperationStatus
from app.orchestration.workflow import (
    OperationCancelledError,
    OperationTarget,
    RetryableStepError,
    StepDefinition,
    StepFailedError,
    WorkflowDefinition,
    workflow_registry,
)

PROVIDER_VALIDATE = "provider.validate"
PROVIDER_DISCOVER = "provider.discover"
PROVIDER_CHECK = "provider.check"
MACHINE_PROVISION = "machine.provision"
MACHINE_POWER = "machine.power"
MACHINE_NETWORK = "machine.network"
MACHINE_DEPROVISION = "machine.deprovision"
NETWORK_DISCOVER = "network.discover"
PENDING_PREFIX = "pending:"


# ---- shared helpers -----------------------------------------------------------------


def open_provider(session: Session, ctx: StepContext, connection: ProviderConnection) -> InfrastructureProvider:
    credential: bytes | None = None
    if connection.credential_id:
        credential = CredentialService(session, ctx.secret_store).reveal(
            connection.organization_id, connection.credential_id
        )
        ctx.redact(credential.decode(errors="ignore").strip())
    return provider_registry.create(connection.provider_type, connection.config, credential)


@contextmanager
def provider_for(ctx: StepContext, connection_id: uuid.UUID) -> Iterator[InfrastructureProvider]:
    with ctx.db() as session:
        connection = session.get(ProviderConnection, connection_id)
        if connection is None or connection.organization_id != ctx.organization_id:
            raise StepFailedError("The provider connection was deleted", code="connection_not_found")
        provider = open_provider(session, ctx, connection)
    try:
        yield provider
    except ProviderUnreachableError as exc:
        raise RetryableStepError(exc.message) from exc
    except ProviderApiError as exc:
        raise StepFailedError(exc.message, code=exc.code) from exc
    finally:
        provider.close()


def _machine(session: Session, machine_id: uuid.UUID) -> Machine:
    machine = session.get(Machine, machine_id)
    if machine is None:
        raise StepFailedError("The machine was removed from the inventory", code="machine_not_found")
    return machine


def _power(value: str) -> PowerState:
    return {"running": PowerState.RUNNING, "stopped": PowerState.STOPPED, "suspended": PowerState.SUSPENDED}.get(
        value, PowerState.UNKNOWN
    )


def _apply_discovered(machine: Machine, found: DiscoveredMachine) -> None:
    machine.external_id = found.external_id
    machine.power_state = _power(found.power_state)
    machine.power_observed_at = datetime.now(UTC)
    if found.addresses:
        machine.addresses = [a.model_dump() for a in found.addresses]
    metadata = dict(machine.provider_metadata or {})
    metadata.update(found.provider_metadata)
    if found.kube_api_endpoint:
        metadata["kube_api_host"] = found.kube_api_endpoint.host
        metadata["kube_api_port"] = str(found.kube_api_endpoint.port)
    machine.provider_metadata = metadata
    if found.ssh_endpoint:
        machine.ssh_host, machine.ssh_port = found.ssh_endpoint.host, found.ssh_endpoint.port
    elif not machine.ssh_host and found.addresses:
        internal = [a for a in found.addresses if a.type == "internal"] or found.addresses
        machine.ssh_host, machine.ssh_port = internal[0].address, 22


def _public_key(session: Session, ctx: StepContext, credential_id: uuid.UUID) -> str:
    credential = session.get(Credential, credential_id)
    if credential is None or credential.kind is not CredentialKind.SSH_PRIVATE_KEY:
        raise StepFailedError("Provisioning needs an SSH private key credential", code="wrong_credential_kind")
    pem = CredentialService(session, ctx.secret_store).reveal(ctx.organization_id, credential_id).decode()
    try:
        key = load_private_key(pem)
    except Exception as exc:
        raise StepFailedError(f"The SSH key credential cannot be loaded: {exc}", code="invalid_key") from exc
    return f"{key.get_name()} {key.get_base64()} kubernetes-platform"


# ---- provider.validate ----------------------------------------------------------------


class ConnectionParams(BaseModel):
    connection_id: uuid.UUID
    connection_name: str


def configured_identity(connection: ProviderConnection) -> dict[str, Any]:
    """The connection's identity fields (endpoint, account, project...) as configured."""
    fields = provider_registry.get_class(connection.provider_type).identity_fields
    return {key: (connection.config or {}).get(key) for key in fields}


def classify_failure(exc: BaseException) -> ValidationFailure:
    """Why a provider call failed, for the connection's status code and the UI's explanation."""
    if isinstance(exc, ProviderTlsError):
        return ValidationFailure.TLS_FAILED
    if isinstance(exc, ProviderUnreachableError):
        return ValidationFailure.UNREACHABLE
    if isinstance(exc, ProviderAuthError):
        return ValidationFailure.AUTH_FAILED
    return ValidationFailure.FAILED


def identity_change(previous: dict[str, Any] | None, reached: dict[str, str]) -> dict[str, tuple[str, str]]:
    """The identity values validation reached that differ from the recorded ones."""
    previous = previous or {}
    return {
        key: (str(previous[key]), value) for key, value in reached.items() if previous.get(key) not in (None, value)
    }


def step_validate(ctx: StepContext) -> dict[str, Any]:
    """Validate once and record the outcome; never retried, so each run is one explicit check.

    The status message is scrubbed of the credential (a provider may quote the request). When
    validation reaches a different account, project or engine than the one recorded while the
    connection owns machines, the connection is marked failed instead of adopting it.
    """
    p: ConnectionParams = ctx.params  # type: ignore[assignment]
    result: ConnectionCheckResult | None = None
    failure: tuple[ValidationFailure, str] | None = None
    with ctx.db() as session:
        connection = session.get(ProviderConnection, p.connection_id)
        if connection is None or connection.organization_id != ctx.organization_id:
            raise StepFailedError("The provider connection was deleted", code="connection_not_found")
        provider_cls = provider_registry.get_class(connection.provider_type)
        try:
            provider: InfrastructureProvider | None = open_provider(session, ctx, connection)
        except PlatformError as exc:
            provider, failure = None, (ValidationFailure.FAILED, exc.message)
    if provider is not None:
        try:
            result = provider.validate_connection()
        except PlatformError as exc:
            failure = (classify_failure(exc), exc.message)
        except Exception as exc:  # a provider bug or unexpected response is still a recorded failure
            failure = (ValidationFailure.FAILED, f"{type(exc).__name__}: {exc}")
        finally:
            provider.close()
    if result is not None and not result.ok:
        failure = (ValidationFailure.REJECTED, result.message)

    reached = {k: result.details[k] for k in provider_cls.identity_details if result and result.details.get(k)}
    with ctx.db() as session:
        connection = session.get(ProviderConnection, p.connection_id)
        if connection is None:
            raise StepFailedError("The provider connection was deleted", code="connection_not_found")
        owned = int(session.scalar(select(func.count()).where(Machine.provider_connection_id == connection.id)) or 0)
        changed = identity_change(connection.validated_identity, reached) if failure is None else {}
        if changed and owned:
            described = "; ".join(
                f"{key} {new} (its machines belong to {key} {old})" for key, (old, new) in changed.items()
            )
            failure = (
                ValidationFailure.IDENTITY_CHANGED,
                f"This connection now reaches {described}. It owns {owned} machine(s), so it cannot move to "
                "another account, project or engine: restore the previous credential or configuration, or "
                "create a separate connection for the new one.",
            )
        connection.last_validated_at = datetime.now(UTC)
        if failure is None:
            connection.status, connection.status_code = ConnectionStatus.CONNECTED, None
            connection.status_message = ctx.scrub(result.message) if result else None
            if reached:
                connection.validated_identity = reached
        else:
            connection.status, connection.status_code = ConnectionStatus.ERROR, failure[0].value
            connection.status_message = ctx.scrub(failure[1])

    if result is not None:
        for key, value in result.details.items():
            ctx.info(f"{key}: {value}")
    outcome: dict[str, Any] = {
        "ok": failure is None,
        "message": ctx.scrub(failure[1] if failure else result.message if result else ""),
        "code": failure[0].value if failure else None,
        "details": result.details if result else {},
    }
    ctx.set_result(outcome)
    if failure is not None:
        raise StepFailedError(outcome["message"], code=failure[0].value, details=outcome["details"])
    ctx.info(outcome["message"])
    return {"ok": True}


workflow_registry.register(
    WorkflowDefinition(
        type=PROVIDER_VALIDATE,
        title="Validate provider connection",
        description="Authenticate against the provider and check that it is usable.",
        params_model=ConnectionParams,
        plan=lambda _p: [StepDefinition("validate", "Connect and validate", step_validate)],
        target=lambda p: OperationTarget(type="provider_connection", id=str(p.connection_id), name=p.connection_name),
        title_for=lambda p: f"Validate provider connection {p.connection_name}",
    )
)


# ---- provider.discover ----------------------------------------------------------------


def step_discover(ctx: StepContext) -> dict[str, Any]:
    p: ConnectionParams = ctx.params  # type: ignore[assignment]
    with provider_for(ctx, p.connection_id) as provider:
        found = provider.discover()
    with ctx.db() as session:
        known = {
            external_id: name
            for external_id, name in session.execute(
                select(Machine.external_id, Machine.name).where(Machine.provider_connection_id == p.connection_id)
            ).all()
        }
        connection = session.get(ProviderConnection, p.connection_id)
        # The identity the inventory was taken with: an import refuses a result taken before
        # the connection was pointed elsewhere.
        identity = configured_identity(connection) if connection else {}
    machines = []
    for item in found:
        entry = item.model_dump(mode="json")
        entry["inventory_machine"] = known.get(item.external_id)
        machines.append(entry)
    ctx.info(f"Found {len(machines)} machine(s); {sum(1 for m in machines if m['inventory_machine'])} in the inventory")
    owned = sum(1 for m in machines if m["managed"])
    ctx.info(f"{owned} of {len(machines)} carry the platform's ownership marker")
    found_ids = {item.external_id for item in found}
    # Inventory machines of this connection the provider no longer lists (removed outside the platform).
    missing = sorted(
        name
        for external_id, name in known.items()
        if external_id not in found_ids and not external_id.startswith(PENDING_PREFIX)
    )
    if missing:
        ctx.warning(f"In the inventory but not found at the provider: {', '.join(missing)}")
    ctx.set_result(
        {
            "machines": machines,
            "missing_from_provider": missing,
            "discovered_at": datetime.now(UTC).isoformat(),
            "identity": identity,
        }
    )
    return {"count": len(machines)}


workflow_registry.register(
    WorkflowDefinition(
        type=PROVIDER_DISCOVER,
        title="Discover machines",
        description="List the machines the provider knows about (read-only).",
        params_model=ConnectionParams,
        plan=lambda _p: [StepDefinition("discover", "List machines", step_discover, max_attempts=2)],
        target=lambda p: OperationTarget(
            type="provider_connection", id=str(p.connection_id), name=p.connection_name, exclusive=False
        ),
        title_for=lambda p: f"Discover machines on {p.connection_name}",
    )
)


# ---- provider.check -------------------------------------------------------------------


def step_check(ctx: StepContext) -> dict[str, Any]:
    """Compare every machine of the connection with the provider (provider_check.py)."""
    from app.modules.infrastructure import provider_check

    p: ConnectionParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        machines = provider_check.checked_machines(session, p.connection_id)
        names = [m.name for m in machines]
    if not names:
        ctx.info("No machines to check (machines being provisioned or destroyed are left to their operation)")
        ctx.set_result({"machines": []})
        return {"checked": 0}
    with provider_for(ctx, p.connection_id) as provider, ctx.db() as session:
        machines = provider_check.checked_machines(session, p.connection_id)
        results = provider_check.check_machines(provider, machines, datetime.now(UTC))
    for name, problems in results.items():
        if problems:
            for item in problems:
                ctx.warning(f"{name}: {item['message']}")
        else:
            ctx.info(f"{name}: matches the provider")
    attention = sum(1 for problems in results.values() if problems)
    ctx.set_result({"machines": [{"name": n, "problems": pr} for n, pr in results.items()], "attention": attention})
    ctx.info(f"Checked {len(results)} machine(s); {attention} need attention")
    return {"checked": len(results), "attention": attention}


workflow_registry.register(
    WorkflowDefinition(
        type=PROVIDER_CHECK,
        title="Check machines against the provider",
        description="Compare each machine with the provider's state and record what needs attention (read-only).",
        params_model=ConnectionParams,
        plan=lambda _p: [StepDefinition("check", "Compare machines with the provider", step_check, max_attempts=2)],
        target=lambda p: OperationTarget(
            type="provider_connection", id=str(p.connection_id), name=p.connection_name, exclusive=False
        ),
        title_for=lambda p: f"Check machines on {p.connection_name}",
    )
)


# ---- machine.provision ----------------------------------------------------------------


class ProvisionParams(BaseModel):
    machine_id: uuid.UUID
    machine_name: str
    connection_id: uuid.UUID
    credential_id: uuid.UUID
    cpu_cores: int = Field(ge=1, le=512)
    memory_mb: int = Field(ge=512)
    disk_gb: int = Field(ge=10)
    ssh_username: str = "platform"
    network: str | None = None
    image: str | None = None
    labels: dict[str, str] = Field(default_factory=dict)
    provider_options: dict[str, Any] = Field(default_factory=dict)
    # Consumed by the shared connect/inspect steps (never set for provisioning).
    accept_host_key_fingerprint: str | None = None


def step_provision(ctx: StepContext) -> dict[str, Any]:
    p: ProvisionParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        machine = _machine(session, p.machine_id)
        machine.lifecycle_state = MachineLifecycleState.PROVISIONING
        public_key = _public_key(session, ctx, p.credential_id)
    request = MachineSpecRequest(
        name=p.machine_name,
        cpu_cores=p.cpu_cores,
        memory_mb=p.memory_mb,
        disk_gb=p.disk_gb,
        network=p.network,
        image=p.image,
        labels=p.labels,
        provider_options=p.provider_options,
        ssh_username=p.ssh_username,
        ssh_public_key=public_key,
    )
    ctx.info(f"Requesting {p.cpu_cores} CPU, {p.memory_mb} MB memory, {p.disk_gb} GB disk")
    with provider_for(ctx, p.connection_id) as provider:
        found = provider.provision(request)
    with ctx.db() as session:
        clash = session.scalar(
            select(Machine.name).where(
                Machine.provider_connection_id == p.connection_id,
                Machine.external_id == found.external_id,
                Machine.id != p.machine_id,
            )
        )
        if clash:
            raise StepFailedError(f"The provider returned {found.external_id}, already registered as '{clash}'")
        machine = _machine(session, p.machine_id)
        _apply_discovered(machine, found)
    ctx.info(f"Machine {found.external_id} created ({found.power_state})")
    return {"external_id": found.external_id}


def step_wait_address(ctx: StepContext) -> dict[str, Any]:
    p: ProvisionParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        machine = _machine(session, p.machine_id)
        if machine.ssh_host:
            return {"host": machine.ssh_host, "port": machine.ssh_port}
        external_id = machine.external_id
    with provider_for(ctx, p.connection_id) as provider:
        status = provider.get_status(MachineRef(external_id=external_id))
    if not status.exists:
        raise StepFailedError("The machine disappeared from the provider", code="machine_gone")
    if not status.addresses and not status.ssh_endpoint:
        raise RetryableStepError("No IP address reported yet (waiting for the guest agent / DHCP)")
    with ctx.db() as session:
        machine = _machine(session, p.machine_id)
        _apply_discovered(
            machine,
            DiscoveredMachine(
                external_id=external_id,
                name=machine.name,
                addresses=status.addresses,
                power_state=status.power_state,
                ssh_endpoint=status.ssh_endpoint,
                kube_api_endpoint=status.kube_api_endpoint,
            ),
        )
        host, port = machine.ssh_host, machine.ssh_port
    ctx.info(f"Address {host}")
    return {"host": host, "port": port}


def step_wait_ssh(ctx: StepContext) -> dict[str, Any]:
    p: ProvisionParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        machine = _machine(session, p.machine_id)
        host, port = machine.ssh_host, machine.ssh_port
    if not host:
        raise StepFailedError("The machine has no address", code="no_address")
    result = discovery.probe(host, port, timeout=5)
    if result is None:
        raise RetryableStepError(f"SSH is not answering on {host}:{port} yet")
    ctx.info(f"SSH answering on {host}:{port}: {result.banner}")
    return {"banner": result.banner}


def on_provision_status(session: Session, op: Operation) -> None:
    machine = session.get(Machine, uuid.UUID(op.params["machine_id"]))
    if machine is None:
        return
    if op.status is OperationStatus.RUNNING and machine.lifecycle_state is MachineLifecycleState.REQUESTED:
        machine.lifecycle_state = MachineLifecycleState.PROVISIONING
    elif op.status in (OperationStatus.FAILED, OperationStatus.CANCELLED):
        if machine.lifecycle_state in (MachineLifecycleState.REQUESTED, MachineLifecycleState.PROVISIONING):
            machine.lifecycle_state = MachineLifecycleState.ERROR
        machine.last_error = (op.error or {}).get("message") or "Provisioning was cancelled"
        if (op.error or {}).get("step") == "inspect":
            machine.inspection_status = InspectionStatus.FAILED
            machine.inspection_attempted_at = op.finished_at or datetime.now(UTC)
            machine.inspection_error = (op.error or {}).get("message")


workflow_registry.register(
    WorkflowDefinition(
        type=MACHINE_PROVISION,
        title="Provision machine",
        description="Create a machine through its provider, wait for SSH and inspect it.",
        params_model=ProvisionParams,
        plan=lambda _p: [
            StepDefinition("provision", "Create the machine", step_provision, max_attempts=3, retry_backoff_seconds=10),
            StepDefinition(
                "wait-address", "Wait for an IP address", step_wait_address, max_attempts=60, retry_backoff_seconds=5
            ),
            StepDefinition("wait-ssh", "Wait for SSH", step_wait_ssh, max_attempts=60, retry_backoff_seconds=3),
            StepDefinition(
                "connect", "Connect over SSH and record host key", step_connect, max_attempts=5, retry_backoff_seconds=5
            ),
            StepDefinition(
                "inspect",
                "Inspect OS, hardware and prerequisites",
                step_inspect,
                max_attempts=2,
                retry_backoff_seconds=5,
            ),
        ],
        target=lambda p: OperationTarget(type="machine", id=str(p.machine_id), name=p.machine_name),
        title_for=lambda p: f"Provision machine {p.machine_name}",
        on_status=on_provision_status,
    )
)


# ---- machine.power ----------------------------------------------------------------------


class PowerParams(BaseModel):
    machine_id: uuid.UUID
    machine_name: str
    connection_id: uuid.UUID
    action: PowerAction


def step_power(ctx: StepContext) -> dict[str, Any]:
    p: PowerParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        external_id = _machine(session, p.machine_id).external_id
    with provider_for(ctx, p.connection_id) as provider:
        status = provider.set_power_state(MachineRef(external_id=external_id), p.action)
    with ctx.db() as session:
        machine = _machine(session, p.machine_id)
        machine.power_state = _power(status.power_state)
        machine.power_observed_at = machine.last_seen_at = datetime.now(UTC)
    ctx.info(
        f"{p.action.value.capitalize()} request accepted for {p.machine_name}; "
        f"observed power state: {status.power_state}"
    )
    ctx.set_result({"power_state": status.power_state})
    return {"power_state": status.power_state}


class NetworkParams(BaseModel):
    machine_id: uuid.UUID
    machine_name: str
    connection_id: uuid.UUID
    request: NetworkConfigRequest


def step_network(ctx: StepContext) -> dict[str, Any]:
    p: NetworkParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        external_id = _machine(session, p.machine_id).external_id
    with provider_for(ctx, p.connection_id) as provider:
        provider.configure_network(MachineRef(external_id=external_id), p.request)
    ctx.info("Provider accepted the network change. Inspect the machine after the provider finishes applying it.")
    return {"network": p.request.network}


workflow_registry.register(
    WorkflowDefinition(
        type=MACHINE_NETWORK,
        title="Configure machine network",
        params_model=NetworkParams,
        description="Apply a provider-supported network change to a platform-managed machine.",
        plan=lambda p: [StepDefinition("network", "Configure network at the provider", step_network)],
        target=lambda p: OperationTarget(type="machine", id=str(p.machine_id), name=p.machine_name),
    )
)


workflow_registry.register(
    WorkflowDefinition(
        type=MACHINE_POWER,
        title="Change machine power state",
        description="Start, stop or reboot a provider-managed machine.",
        params_model=PowerParams,
        plan=lambda p: [StepDefinition("power", f"{p.action.value.capitalize()} the machine", step_power)],
        target=lambda p: OperationTarget(type="machine", id=str(p.machine_id), name=p.machine_name),
        title_for=lambda p: f"{p.action.value.capitalize()} machine {p.machine_name}",
    )
)


# ---- machine.deprovision --------------------------------------------------------------


class DeprovisionParams(BaseModel):
    machine_id: uuid.UUID
    machine_name: str
    connection_id: uuid.UUID


def step_destroy(ctx: StepContext) -> dict[str, Any]:
    p: DeprovisionParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        machine = _machine(session, p.machine_id)
        machine.lifecycle_state = MachineLifecycleState.DEPROVISIONING
        external_id = machine.external_id
    with provider_for(ctx, p.connection_id) as provider:
        if external_id.startswith(PENDING_PREFIX):
            # Provisioning never reported an ID: look the machine up by name.
            match = next((m for m in provider.discover() if m.name == p.machine_name), None)
            if match is None:
                ctx.info("Nothing was created at the provider")
                return {"deleted": None}
            external_id = match.external_id
        report = provider.delete(MachineRef(external_id=external_id))
    ctx.info(f"Deleted {external_id} at the provider")
    cleanup: dict[str, list[str]] = report.model_dump() if report else {}
    for item in cleanup.get("removed", []):
        ctx.info(f"Removed {item}")
    for item in cleanup.get("left_behind", []):
        ctx.warning(f"Left behind: {item}")
    return {"deleted": external_id, "cleanup": cleanup}


def step_forget(ctx: StepContext) -> dict[str, Any]:
    p: DeprovisionParams = ctx.params  # type: ignore[assignment]
    with ctx.db() as session:
        machine = session.get(Machine, p.machine_id)
        if machine is not None:
            session.delete(machine)
    ctx.info(f"{p.machine_name} removed from the inventory")
    destroyed = ctx.outputs.get("destroy", {})
    ctx.set_result(
        {"machine": p.machine_name, "deleted": destroyed.get("deleted"), "cleanup": destroyed.get("cleanup", {})}
    )
    return {}


def on_deprovision_status(session: Session, op: Operation) -> None:
    if op.status is not OperationStatus.FAILED:
        return
    machine = session.get(Machine, uuid.UUID(op.params["machine_id"]))
    if machine is not None:
        machine.lifecycle_state = MachineLifecycleState.ERROR
        machine.last_error = (op.error or {}).get("message")


workflow_registry.register(
    WorkflowDefinition(
        type=MACHINE_DEPROVISION,
        title="Destroy machine",
        description="Delete a platform-provisioned machine at its provider and remove it from the inventory.",
        params_model=DeprovisionParams,
        plan=lambda _p: [
            StepDefinition("destroy", "Delete at the provider", step_destroy, max_attempts=3, retry_backoff_seconds=10),
            StepDefinition("forget", "Remove from the inventory", step_forget),
        ],
        target=lambda p: OperationTarget(type="machine", id=str(p.machine_id), name=p.machine_name),
        title_for=lambda p: f"Destroy machine {p.machine_name}",
        destructive=True,
        on_status=on_deprovision_status,
    )
)


# ---- network.discover -------------------------------------------------------------------


class NetworkDiscoverParams(BaseModel):
    ranges: list[str] = Field(min_length=1, max_length=discovery.MAX_RANGES)
    ports: list[int] = Field(default_factory=lambda: [22], min_length=1, max_length=discovery.MAX_PORTS)
    timeout_seconds: float = Field(
        default=discovery.DEFAULT_TIMEOUT, ge=discovery.TIMEOUT_RANGE[0], le=discovery.TIMEOUT_RANGE[1]
    )


def inventory_matches(session: Session, organization_id: uuid.UUID) -> tuple[dict[str, Any], dict[str, Any]]:
    """Machines by SSH endpoint, and by any address they are known to have."""
    endpoints: dict[str, Any] = {}
    addresses: dict[str, Any] = {}
    rows = session.execute(
        select(Machine.id, Machine.name, Machine.ssh_host, Machine.ssh_port, Machine.addresses).where(
            Machine.organization_id == organization_id
        )
    ).all()
    for machine_id, name, host, port, known in rows:
        ref = {"machine_id": str(machine_id), "name": name}
        if host:
            endpoints[discovery.endpoint(host, port)] = ref
            addresses.setdefault(host, ref)
        for item in known or []:
            if item.get("address"):
                addresses.setdefault(str(item["address"]), ref)
    return endpoints, addresses


def step_scan(ctx: StepContext) -> dict[str, Any]:
    p: NetworkDiscoverParams = ctx.params  # type: ignore[assignment]
    settings = get_settings()
    addresses = discovery.parse_targets(p.ranges, allow_public=settings.discovery_allow_public_ranges)
    ctx.info(
        f"Probing {len(addresses)} address(es) on port(s) {', '.join(map(str, p.ports))}, "
        f"{settings.discovery_concurrency} at a time, {p.timeout_seconds:g} s timeout. No credentials are sent."
    )

    def progress(done: int, total: int) -> None:
        ctx.set_progress(done / total)
        if done == total or done % 512 < settings.discovery_concurrency:
            ctx.info(f"{done}/{total} probes done")

    report = discovery.scan(
        addresses,
        p.ports,
        timeout=p.timeout_seconds,
        concurrency=settings.discovery_concurrency,
        on_progress=progress,
        should_stop=ctx.is_cancel_requested,
    )
    with ctx.db() as session:
        endpoints, known = inventory_matches(session, ctx.organization_id)
    for host in report.hosts:
        address, port = str(host["address"]), int(str(host["port"]))
        exact = endpoints.get(discovery.endpoint(address, port))
        match: dict[str, Any] | None = None
        if exact:
            match = {**exact, "match": "endpoint"}
        elif address in known:
            # The address belongs to a machine, reached on another port or through another address.
            match = {**known[address], "match": "address"}
        host["inventory"] = match
        host["registered_as"] = exact["name"] if exact else None
        ctx.info(
            f"{address}:{port}  {host['banner']}"
            + (f"  ({host['hostname']})" if host["hostname"] else "")
            + (f"  [in the inventory as {match['name']}]" if match else "")
        )
    result = {
        "hosts": report.hosts,
        "targets": report.targets,
        "counts": report.counts,
        "scanned": report.probed,
        "total": report.total,
        "complete": report.complete,
        "ranges": p.ranges,
        "ports": p.ports,
        "timeout_seconds": p.timeout_seconds,
    }
    summary = ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in report.counts.items() if n)
    if not report.complete:
        # Stopped by a cancel request: keep the results so far on the cancelled operation.
        result["stopped"] = "cancelled"
        with ctx.db() as session:
            session.execute(update(Operation).where(Operation.id == ctx.operation_id).values(result=result))
        ctx.warning(f"Stopped after {report.probed}/{report.total} probes ({summary}); the results so far are kept")
        raise OperationCancelledError()
    ctx.set_result(result)
    ctx.info(f"Found {len(report.hosts)} SSH server(s): {summary}")
    return {"found": len(report.hosts)}


def _scan_title(p: NetworkDiscoverParams) -> str:
    shown = ", ".join(p.ranges[:3]) + (f" (+{len(p.ranges) - 3})" if len(p.ranges) > 3 else "")
    return f"Network discovery {shown}"


workflow_registry.register(
    WorkflowDefinition(
        type=NETWORK_DISCOVER,
        title="Network discovery",
        description="Probe address ranges for SSH servers.",
        params_model=NetworkDiscoverParams,
        plan=lambda _p: [StepDefinition("scan", "Probe addresses", step_scan)],
        target=lambda _p: OperationTarget(type="network", id="discovery", name="Network discovery", exclusive=False),
        title_for=_scan_title,
    )
)
