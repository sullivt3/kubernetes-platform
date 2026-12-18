"""Machine inventory management."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConfirmationRequiredError, ConflictError, NotFoundError, ValidationFailedError
from app.core.principal import Principal
from app.modules.auditing import service as audit
from app.modules.cluster_lifecycle.models import Cluster, ClusterMachine
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.infrastructure.host_access import normalize_fingerprint
from app.modules.infrastructure.models import Machine, MachineConnectivity, MachineLifecycleState, ProviderConnection
from app.modules.infrastructure.workflows import MACHINE_INSPECT
from app.modules.providers.registry import provider_registry
from app.modules.providers.types import ProviderType
from app.orchestration.models import ACTIVE_STATUSES, Operation
from app.orchestration.service import OperationService

# Machine names become Kubernetes node names: RFC 1123 label.
NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.\-:]{0,251}[A-Za-z0-9])?$")
SSH_CONNECTION_NAME = "Linux servers (SSH)"


def same_project(column: Any, project_id: uuid.UUID | None) -> Any:
    """Match rows of exactly this scope: the project, or the organization level when None."""
    return column.is_(None) if project_id is None else column == project_id


# Machine names (Kubernetes node names) and SSH addresses are unique per organization. The API
# session only reads the active project's rows, so these checks query the table directly to see
# every project of the organization.
_MACHINES = Machine.__table__.c


def machine_name_taken(session: Session, organization_id: uuid.UUID, name: str) -> bool:
    query = select(func.count()).where(_MACHINES.organization_id == organization_id, _MACHINES.name == name)
    return bool(session.scalar(query))


def machine_address_taken(
    session: Session, organization_id: uuid.UUID, host: str, port: int, *, exclude: uuid.UUID | None = None
) -> bool:
    query = select(func.count()).where(
        _MACHINES.organization_id == organization_id,
        or_(
            _MACHINES.external_id == f"{host}:{port}",
            and_(_MACHINES.ssh_host == host, _MACHINES.ssh_port == port),
        ),
    )
    if exclude is not None:
        query = query.where(_MACHINES.id != exclude)
    return bool(session.scalar(query))


def _fingerprint(value: str) -> str:
    try:
        return normalize_fingerprint(value)
    except ValueError as exc:
        raise ValidationFailedError(str(exc)) from exc


class MachineService:
    def __init__(self, session: Session, operations: OperationService) -> None:
        self.session = session
        self.operations = operations

    def ensure_ssh_connection(self, principal: Principal) -> ProviderConnection:
        """The built-in SSH connection of the active scope: the project, or the organization level."""
        connection = self.session.scalar(
            select(ProviderConnection).where(
                ProviderConnection.organization_id == principal.organization_id,
                same_project(ProviderConnection.project_id, principal.project_id),
                ProviderConnection.provider_type == ProviderType.SSH,
                ProviderConnection.name == SSH_CONNECTION_NAME,
            )
        )
        if connection is None:
            connection = ProviderConnection(
                organization_id=principal.organization_id,
                name=SSH_CONNECTION_NAME,
                provider_type=ProviderType.SSH,
                config={},
            )
            self.session.add(connection)
            self.session.flush()
        return connection

    def register(
        self,
        principal: Principal,
        *,
        name: str,
        host: str,
        port: int | None,
        username: str | None,
        credential_id: uuid.UUID,
        labels: dict[str, str] | None = None,
        host_key_fingerprint: str | None = None,
    ) -> tuple[Machine, Operation]:
        if not NAME_RE.match(name):
            raise ValidationFailedError(
                "Machine names must be lowercase letters, digits and '-' (they become Kubernetes node names)"
            )
        if not HOST_RE.match(host):
            raise ValidationFailedError("Host must be a hostname or IP address")
        expected = _fingerprint(host_key_fingerprint) if host_key_fingerprint else None
        credential = self.session.get(Credential, credential_id)
        if credential is None or credential.organization_id != principal.organization_id:
            raise ValidationFailedError("Credential not found")
        if credential.kind not in (CredentialKind.SSH_PRIVATE_KEY, CredentialKind.SSH_PASSWORD):
            raise ValidationFailedError("Machines need an SSH private key or SSH password credential")

        connection = self.ensure_ssh_connection(principal)
        provider = provider_registry.create(ProviderType.SSH, connection.config, None)
        endpoint = provider.connection_endpoint(host, port, username or credential.public_metadata.get("username"))
        external_id = f"{endpoint.host}:{endpoint.port}"
        if machine_name_taken(self.session, principal.organization_id, name) or machine_address_taken(
            self.session, principal.organization_id, endpoint.host, endpoint.port
        ):
            raise ConflictError(
                f"A machine named '{name}' or at {external_id} is already registered in this organization"
                " (possibly in another project)"
            )

        machine = Machine(
            organization_id=principal.organization_id,
            name=name,
            provider_connection_id=connection.id,
            external_id=external_id,
            lifecycle_state=MachineLifecycleState.REQUESTED,
            ssh_host=endpoint.host,
            ssh_port=endpoint.port,
            ssh_username=endpoint.username,
            access_credential_id=credential.id,
            labels=labels or {},
            host_key_expected_fingerprint=expected,
        )
        self.session.add(machine)
        self.session.flush()
        audit.record(
            self.session,
            principal=principal,
            action="machine.register",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=name,
            details={
                "address": external_id,
                "username": endpoint.username,
                "credential": credential.name,
                "expected_fingerprint": expected,
            },
        )
        self.session.commit()
        operation = self.operations.submit(
            principal, MACHINE_INSPECT, {"machine_id": str(machine.id), "machine_name": name}
        )
        return self.get(principal, machine.id), operation

    def update_address(self, principal: Principal, machine_id: uuid.UUID, *, host: str) -> tuple[Machine, Operation]:
        machine = self.get(principal, machine_id)
        connection = self.session.get(ProviderConnection, machine.provider_connection_id)
        if connection is None or connection.provider_type != ProviderType.SSH or machine.provisioned:
            raise ValidationFailedError("Only registered SSH machines support address updates")
        host = host.strip()
        if not HOST_RE.fullmatch(host) or len(f"{host}:{machine.ssh_port}") > 255:
            raise ValidationFailedError("Host must be a hostname or IP address")

        cluster_id = self.session.scalar(
            select(ClusterMachine.cluster_id).where(ClusterMachine.machine_id == machine.id)
        )
        self._refuse_if_busy(principal, machine, cluster_id, "change its address")

        external_id = f"{host}:{machine.ssh_port}"
        if machine_address_taken(self.session, principal.organization_id, host, machine.ssh_port, exclude=machine.id):
            raise ConflictError(
                f"A machine at {external_id} is already registered in this organization (possibly in another "
                "project); one address can belong to only one machine",
                details={"reason": "address_in_use", "address": external_id},
            )
        previous = machine.ssh_host
        machine.ssh_host = host
        machine.connectivity_status = MachineConnectivity.UNKNOWN
        machine.connectivity_checked_at = None
        machine.connectivity_source = None
        machine.connectivity_operation_id = None
        machine.connectivity_error = None
        machine.external_id = external_id
        # Observed addresses/readiness belong to the previous inspection. The pinned
        # identity stays intact, so a different server at the new IP cannot be trusted silently.
        machine.addresses = []
        machine.checks = []
        machine.os_info = {}
        machine.hardware = {}
        machine.inspected_at = None
        machine.inspection_status = None
        machine.inspection_attempted_at = None
        machine.inspection_error = None
        machine.inspection_changes = []
        machine.lifecycle_state = MachineLifecycleState.REQUESTED
        machine.last_error = None
        audit.record(
            self.session,
            principal=principal,
            action="machine.update_address",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=machine.name,
            details={"previous_host": previous, "host": host, "port": machine.ssh_port},
        )
        try:
            # submit commits the endpoint, audit and inspection together before dispatch.
            operation = self.operations.submit(
                principal, MACHINE_INSPECT, {"machine_id": str(machine.id), "machine_name": machine.name}
            )
        except IntegrityError as exc:
            self.session.rollback()
            raise ConflictError("The address is already registered; refresh the machine inventory") from exc
        return self.get(principal, machine.id), operation

    def inspect(
        self,
        principal: Principal,
        machine_id: uuid.UUID,
        *,
        accept_new_host_key: bool,
        confirm: str | None,
        host_key_fingerprint: str | None = None,
    ) -> Operation:
        machine = self.get(principal, machine_id)
        if not accept_new_host_key:
            return self.operations.submit(
                principal, MACHINE_INSPECT, {"machine_id": str(machine.id), "machine_name": machine.name}
            )
        if not host_key_fingerprint:
            raise ValidationFailedError(
                "Accepting a new host key needs the new key's SHA-256 fingerprint, verified on the server "
                "(ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub)",
                details={"presented_fingerprint": machine.host_key_presented_fingerprint},
            )
        new = _fingerprint(host_key_fingerprint)
        if new == machine.host_key_fingerprint:
            raise ValidationFailedError("This key is already the trusted key; inspect normally instead")
        if confirm != machine.name:
            raise ConfirmationRequiredError(
                "Accepting a new host key replaces the server identity the platform trusts. "
                "Repeat the machine name to confirm.",
                details={"expected_confirmation": machine.name},
            )
        audit.record(
            self.session,
            principal=principal,
            action="machine.host_key.retrust_requested",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=machine.name,
            details={
                "previous_fingerprint": machine.host_key_fingerprint,
                "new_fingerprint": new,
                "presented_fingerprint": machine.host_key_presented_fingerprint,
            },
        )
        # submit commits the audit event together with the operation.
        return self.operations.submit(
            principal,
            MACHINE_INSPECT,
            {"machine_id": str(machine.id), "machine_name": machine.name, "accept_host_key_fingerprint": new},
        )

    def list_machines(self, principal: Principal) -> list[tuple[Machine, uuid.UUID | None, str | None, str | None]]:
        """Machines with (cluster id, cluster name, role) when assigned."""
        rows = self.session.execute(
            select(Machine, Cluster.id, Cluster.name, ClusterMachine.role)
            .outerjoin(ClusterMachine, ClusterMachine.machine_id == Machine.id)
            .outerjoin(Cluster, Cluster.id == ClusterMachine.cluster_id)
            .where(Machine.organization_id == principal.organization_id)
            .order_by(Machine.name)
        ).all()
        return [(m, cid, c, r.value if r else None) for m, cid, c, r in rows]

    def connections(self, principal: Principal) -> dict[uuid.UUID, tuple[str, str]]:
        """Connection id -> (name, provider type), for labelling machines."""
        rows = self.session.execute(
            select(ProviderConnection.id, ProviderConnection.name, ProviderConnection.provider_type).where(
                ProviderConnection.organization_id == principal.organization_id
            )
        ).all()
        return {cid: (name, ptype.value) for cid, name, ptype in rows}

    def get(self, principal: Principal, machine_id: uuid.UUID) -> Machine:
        machine = self.session.get(Machine, machine_id, populate_existing=True)
        if machine is None or machine.organization_id != principal.organization_id:
            raise NotFoundError("Machine not found")
        return machine

    def _refuse_if_busy(
        self, principal: Principal, machine: Machine, cluster_id: uuid.UUID | None, action: str
    ) -> None:
        """Refuse while an operation runs on the machine (or its cluster), naming the operation."""
        targets = [and_(Operation.target_type == "machine", Operation.target_id == str(machine.id))]
        if cluster_id is not None:
            targets.append(and_(Operation.target_type == "cluster", Operation.target_id == str(cluster_id)))
        busy = self.session.scalars(
            select(Operation)
            .where(
                Operation.organization_id == principal.organization_id,
                Operation.status.in_(ACTIVE_STATUSES),
                or_(*targets),
            )
            .order_by(Operation.created_at)
            .limit(1)
        ).first()
        if busy is not None:
            on = "its cluster" if busy.target_type == "cluster" else machine.name
            raise ConflictError(
                f'Cannot {action} while "{busy.title}" is {busy.status.value} on {on}. '
                "Wait for it to finish, or cancel it, then try again.",
                details={
                    "reason": "operation_in_progress",
                    "operation_id": str(busy.id),
                    "operation_title": busy.title,
                    "operation_status": busy.status.value,
                },
            )

    def cluster_ref(self, machine_id: uuid.UUID) -> tuple[uuid.UUID | None, str | None, str | None]:
        """(cluster id, cluster name, role) when the machine is assigned to a cluster."""
        row = self.session.execute(
            select(Cluster.id, Cluster.name, ClusterMachine.role)
            .join(ClusterMachine, ClusterMachine.cluster_id == Cluster.id)
            .where(ClusterMachine.machine_id == machine_id)
        ).first()
        return (row[0], row[1], row[2].value) if row else (None, None, None)

    def assignment(self, machine_id: uuid.UUID) -> tuple[str | None, str | None]:
        row = self.session.execute(
            select(Cluster.name, ClusterMachine.role)
            .join(ClusterMachine, ClusterMachine.cluster_id == Cluster.id)
            .where(ClusterMachine.machine_id == machine_id)
        ).first()
        return (row[0], row[1].value) if row else (None, None)

    def delete(self, principal: Principal, machine_id: uuid.UUID, *, confirm: str | None) -> None:
        machine = self.get(principal, machine_id)
        if confirm != machine.name:
            raise ConfirmationRequiredError(
                "Removing a machine from the inventory cannot be undone. Repeat its name to confirm.",
                details={"expected_confirmation": machine.name},
            )
        cluster_id, cluster, role = self.cluster_ref(machine.id)
        if cluster_id is not None:
            raise cluster_member_conflict(machine.name, cluster_id, cluster, role, "removed from the inventory")
        self._refuse_if_busy(principal, machine, None, "remove it")
        audit.record(
            self.session,
            principal=principal,
            action="machine.delete",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=machine.name,
            details={"address": machine.external_id},
        )
        self.session.delete(machine)
        self.session.commit()


def platform_cluster_of(session: Session, machine_id: uuid.UUID) -> tuple[str, str] | None:
    """(cluster name, role) of the platform cluster the machine is assigned to, if any."""
    row = session.execute(
        select(Cluster.name, ClusterMachine.role)
        .join(ClusterMachine, ClusterMachine.cluster_id == Cluster.id)
        .where(ClusterMachine.machine_id == machine_id)
    ).first()
    return (row[0], row[1].value) if row else None


def cluster_member_conflict(
    name: str, cluster_id: uuid.UUID, cluster: str | None, role: str | None, action: str
) -> ConflictError:
    role_text = (role or "node").replace("_", "-")
    return ConflictError(
        f"{name} is a {role_text} node of cluster '{cluster}', so it cannot be {action}. "
        f"Remove the node from cluster '{cluster}' first, or delete the cluster.",
        details={"reason": "cluster_member", "cluster_id": str(cluster_id), "cluster_name": cluster, "role": role},
    )
