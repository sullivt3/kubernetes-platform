"""Provider connections and provider-driven machine lifecycle (provision, import,
power, destroy). Every change is audited; long-running work is an operation."""

from __future__ import annotations

import hashlib
import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import (
    CapabilityNotSupportedError,
    ConfirmationRequiredError,
    ConflictError,
    NotFoundError,
    ValidationFailedError,
)
from app.core.principal import Principal
from app.modules.auditing import service as audit
from app.modules.credentials.models import Credential, CredentialKind
from app.modules.infrastructure import provider_workflows as wf
from app.modules.infrastructure.models import (
    ConnectionStatus,
    Machine,
    MachineLifecycleState,
    ProviderConnection,
)
from app.modules.infrastructure.service import (
    HOST_RE,
    NAME_RE,
    SSH_CONNECTION_NAME,
    MachineService,
    cluster_member_conflict,
    machine_name_taken,
    same_project,
)
from app.modules.infrastructure.workflows import MACHINE_INSPECT
from app.modules.providers.base import InfrastructureProvider
from app.modules.providers.registry import provider_registry
from app.modules.providers.types import ImplementationStatus, PowerAction, ProviderCapability, ProviderType
from app.orchestration.models import ACTIVE_STATUSES as ACTIVE_OPERATION_STATUSES
from app.orchestration.models import Operation, OperationStatus
from app.orchestration.service import OperationService

CONNECTION_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._()-]{0,126}[A-Za-z0-9)]$")
MAX_BATCH = 20


def _not_owned(machine: Machine, action: str) -> ConflictError:
    return ConflictError(
        f"{machine.name} does not carry the platform's ownership marker (it was not created by the platform), "
        f"so it cannot be {action} from here. It can still be inspected and used over SSH.",
        details={"reason": "not_platform_owned"},
    )


def _names(machines: list[Machine], limit: int = 5) -> str:
    shown = ", ".join(m.name for m in machines[:limit])
    return shown + (f" and {len(machines) - limit} more" if len(machines) > limit else "")


class ProviderConnectionService:
    def __init__(self, session: Session, operations: OperationService) -> None:
        self.session = session
        self.operations = operations

    # ---- connections ------------------------------------------------------------------

    def list_connections(self, principal: Principal) -> list[tuple[ProviderConnection, int]]:
        rows = self.session.execute(
            select(ProviderConnection, func.count(Machine.id))
            .outerjoin(Machine, Machine.provider_connection_id == ProviderConnection.id)
            .where(ProviderConnection.organization_id == principal.organization_id)
            .group_by(ProviderConnection.id)
            .order_by(ProviderConnection.name)
        ).all()
        return [(c, n) for c, n in rows]

    def get(self, principal: Principal, connection_id: uuid.UUID) -> ProviderConnection:
        connection = self.session.get(ProviderConnection, connection_id, populate_existing=True)
        if connection is None or connection.organization_id != principal.organization_id:
            raise NotFoundError("Provider connection not found")
        return connection

    def machine_count(self, connection_id: uuid.UUID) -> int:
        return int(
            self.session.scalar(select(func.count()).where(Machine.provider_connection_id == connection_id)) or 0
        )

    def credential(self, connection: ProviderConnection) -> Credential | None:
        """The connection's credential record (for its name and kind; the value stays sealed)."""
        return self.session.get(Credential, connection.credential_id) if connection.credential_id else None

    def owned_machines(self, connection_id: uuid.UUID) -> list[Machine]:
        """The machines that belong to a connection, by name."""
        return list(
            self.session.scalars(
                select(Machine).where(Machine.provider_connection_id == connection_id).order_by(Machine.name)
            )
        )

    def latest_validations(self, principal: Principal, connection_ids: list[uuid.UUID]) -> dict[uuid.UUID, Operation]:
        """The most recent ``provider.validate`` operation of each connection."""
        if not connection_ids:
            return {}
        ranked = (
            select(
                Operation.id,
                func.row_number()
                .over(partition_by=Operation.target_id, order_by=Operation.created_at.desc())
                .label("rank"),
            )
            .where(
                Operation.organization_id == principal.organization_id,
                Operation.type == wf.PROVIDER_VALIDATE,
                Operation.target_type == "provider_connection",
                Operation.target_id.in_([str(i) for i in connection_ids]),
            )
            .subquery()
        )
        rows = self.session.scalars(
            select(Operation).join(ranked, ranked.c.id == Operation.id).where(ranked.c.rank == 1)
        )
        return {uuid.UUID(str(op.target_id)): op for op in rows}

    def _refuse_if_busy(self, principal: Principal, connection: ProviderConnection, action: str) -> None:
        """Refuse while an operation runs on the connection, naming the operation."""
        busy = self.session.scalars(
            select(Operation)
            .where(
                Operation.organization_id == principal.organization_id,
                Operation.status.in_(ACTIVE_OPERATION_STATUSES),
                Operation.target_type == "provider_connection",
                Operation.target_id == str(connection.id),
            )
            .order_by(Operation.created_at)
            .limit(1)
        ).first()
        if busy is not None:
            raise ConflictError(
                f'Cannot {action} while "{busy.title}" is {busy.status.value}. '
                "Wait for it to finish, or cancel it, then try again.",
                details={
                    "reason": "operation_in_progress",
                    "operation_id": str(busy.id),
                    "operation_title": busy.title,
                    "operation_status": busy.status.value,
                },
            )

    def _provider_class(self, provider_type: ProviderType) -> type[InfrastructureProvider]:
        cls = provider_registry.get_class(provider_type)
        if cls.implementation_status is ImplementationStatus.PLANNED:
            raise ValidationFailedError(
                f"The {cls.display_name} provider is not implemented yet (planned for Phase {cls.planned_phase})"
            )
        if provider_type is ProviderType.SSH:
            raise ValidationFailedError(
                "SSH servers do not need a connection; register them under Infrastructure → Machines"
            )
        return cls

    def _check_credential(
        self, principal: Principal, cls: type[InfrastructureProvider], credential_id: uuid.UUID | None
    ) -> Credential | None:
        if credential_id is None:
            if cls.credential_required:
                raise ValidationFailedError(f"{cls.display_name} needs a credential")
            return None
        credential = self.session.get(Credential, credential_id)
        if credential is None or credential.organization_id != principal.organization_id:
            raise ValidationFailedError("Credential not found")
        if cls.credential_kinds and credential.kind not in cls.credential_kinds:
            accepted = ", ".join(sorted(k.value for k in cls.credential_kinds))
            raise ValidationFailedError(f"{cls.display_name} needs a credential of kind {accepted}")
        return credential

    def create(
        self,
        principal: Principal,
        *,
        name: str,
        provider_type: ProviderType,
        config: dict[str, Any],
        credential_id: uuid.UUID | None,
    ) -> tuple[ProviderConnection, Operation]:
        name = name.strip()
        if not CONNECTION_NAME_RE.match(name) or name == SSH_CONNECTION_NAME:
            raise ValidationFailedError("Choose a name of 2-128 letters, digits, spaces and . _ ( ) -")
        cls = self._provider_class(provider_type)
        validated = provider_registry.validate_config(provider_type, config)
        credential = self._check_credential(principal, cls, credential_id)
        if self.session.scalar(
            select(func.count()).where(
                ProviderConnection.organization_id == principal.organization_id,
                same_project(ProviderConnection.project_id, principal.project_id),
                ProviderConnection.name == name,
            )
        ):
            raise ConflictError(f"A provider connection named '{name}' already exists")
        connection = ProviderConnection(
            organization_id=principal.organization_id,
            name=name,
            provider_type=provider_type,
            config=validated.model_dump(mode="json", exclude_none=True),
            credential_id=credential.id if credential else None,
            status=ConnectionStatus.UNKNOWN,
        )
        self.session.add(connection)
        self.session.flush()
        audit.record(
            self.session,
            principal=principal,
            action="provider_connection.create",
            resource_type="provider_connection",
            resource_id=connection.id,
            resource_name=name,
            details={"provider": provider_type.value, "credential": credential.name if credential else None},
        )
        self.session.commit()
        operation = self.validate(principal, connection.id)
        return self.get(principal, connection.id), operation

    def update(
        self,
        principal: Principal,
        connection_id: uuid.UUID,
        *,
        config: dict[str, Any] | None,
        credential_id: uuid.UUID | None,
        clear_credential: bool = False,
    ) -> tuple[ProviderConnection, Operation]:
        """Change a connection's configuration or credential, then validate it again.

        An identity field (the provider's ``identity_fields``: endpoint, account, project...)
        cannot change while the connection owns machines, because they live behind the old
        value. Without machines the change is allowed; the recorded identity is reset and the
        connection is unusable for provisioning until the new validation passes.
        """
        connection = self.get(principal, connection_id)
        cls = self._provider_class(connection.provider_type)
        self._refuse_if_busy(principal, connection, "change it")
        changed: list[str] = []
        identity: dict[str, dict[str, Any]] = {}
        if config is not None:
            new_config = provider_registry.validate_config(connection.provider_type, config).model_dump(
                mode="json", exclude_none=True
            )
            old_config = connection.config or {}
            changed = sorted(k for k in {*old_config, *new_config} if old_config.get(k) != new_config.get(k))
            identity = {
                k: {"from": old_config.get(k), "to": new_config.get(k)} for k in cls.identity_fields if k in changed
            }
            if identity:
                machines = self.owned_machines(connection.id)
                if machines:
                    raise ConflictError(
                        f"Cannot change {', '.join(identity)} while {len(machines)} machine(s) belong to "
                        f"'{connection.name}' ({_names(machines)}): they live behind the current value. "
                        "Create a separate connection for the new one, or destroy or remove the machines first.",
                        details={
                            "reason": "identity_change",
                            "fields": sorted(identity),
                            "machines": [m.name for m in machines],
                        },
                    )
                connection.validated_identity = None
            connection.config = new_config
        if credential_id is not None or clear_credential:
            credential = self._check_credential(principal, cls, None if clear_credential else credential_id)
            if credential_id != connection.credential_id or clear_credential:
                changed.append("credential")
            connection.credential_id = credential.id if credential else None
        connection.status, connection.status_code = ConnectionStatus.UNKNOWN, None
        audit.record(
            self.session,
            principal=principal,
            action="provider_connection.update",
            resource_type="provider_connection",
            resource_id=connection.id,
            resource_name=connection.name,
            # Configuration is non-secret; identity values are kept so the change can be traced.
            details={"changed": changed, "identity": identity},
        )
        self.session.commit()
        operation = self.validate(principal, connection.id)
        return self.get(principal, connection.id), operation

    def delete(self, principal: Principal, connection_id: uuid.UUID, *, confirm: str | None) -> None:
        connection = self.get(principal, connection_id)
        if connection.provider_type is ProviderType.SSH:
            raise ConflictError("The built-in SSH connection is managed by the platform")
        machines = self.owned_machines(connection.id)
        if machines:
            raise ConflictError(
                f"{len(machines)} machine(s) still belong to '{connection.name}' ({_names(machines)}). "
                "Destroy them (platform-created machines) or remove them from the inventory first; "
                "deleting the connection would leave them without a way to reach the provider.",
                details={"reason": "machines_exist", "machines": [m.name for m in machines]},
            )
        self._refuse_if_busy(principal, connection, "delete it")
        if confirm != connection.name:
            raise ConfirmationRequiredError(
                "Deleting a provider connection cannot be undone. Repeat its name to confirm.",
                details={"expected_confirmation": connection.name},
            )
        audit.record(
            self.session,
            principal=principal,
            action="provider_connection.delete",
            resource_type="provider_connection",
            resource_id=connection.id,
            resource_name=connection.name,
        )
        self.session.delete(connection)
        self.session.commit()

    def _params(self, connection: ProviderConnection) -> dict[str, Any]:
        return {"connection_id": str(connection.id), "connection_name": connection.name}

    def validate(self, principal: Principal, connection_id: uuid.UUID) -> Operation:
        connection = self.get(principal, connection_id)
        cls = self._provider_class(connection.provider_type)
        self._require(cls, ProviderCapability.VALIDATE_CONNECTION)
        return self.operations.submit(principal, wf.PROVIDER_VALIDATE, self._params(connection))

    def check(self, principal: Principal, connection_id: uuid.UUID) -> Operation:
        """Compare the connection's machines with the provider (read-only; ``provider.check``)."""
        connection = self.get(principal, connection_id)
        self._require(self._provider_class(connection.provider_type), ProviderCapability.STATUS)
        return self.operations.submit(principal, wf.PROVIDER_CHECK, self._params(connection))

    def discover(self, principal: Principal, connection_id: uuid.UUID) -> Operation:
        connection = self.get(principal, connection_id)
        self._require(self._provider_class(connection.provider_type), ProviderCapability.DISCOVER)
        return self.operations.submit(principal, wf.PROVIDER_DISCOVER, self._params(connection))

    @staticmethod
    def _require(cls: type[InfrastructureProvider], capability: ProviderCapability) -> None:
        if capability not in cls.capabilities:
            raise CapabilityNotSupportedError(
                f"{cls.display_name} does not support '{capability.value}'",
                details={"provider": cls.provider_type.value, "capability": capability.value},
            )

    # ---- machines through a provider ----------------------------------------------------

    def _ssh_key(self, principal: Principal, credential_id: uuid.UUID) -> Credential:
        credential = self.session.get(Credential, credential_id)
        if credential is None or credential.organization_id != principal.organization_id:
            raise ValidationFailedError("Credential not found")
        if credential.kind is not CredentialKind.SSH_PRIVATE_KEY:
            raise ValidationFailedError(
                "New machines are accessed with an SSH key: choose an SSH private key credential "
                "(its public key is installed on the machine)"
            )
        return credential

    def _check_new_name(self, principal: Principal, name: str) -> None:
        if not NAME_RE.match(name):
            raise ValidationFailedError(
                f"'{name}': machine names must be lowercase letters, digits and '-' (they become Kubernetes node names)"
            )
        if machine_name_taken(self.session, principal.organization_id, name):
            raise ConflictError(
                f"A machine named '{name}' already exists in this organization (possibly in another project)"
            )

    def provision(
        self,
        principal: Principal,
        connection_id: uuid.UUID,
        *,
        names: list[str],
        cpu_cores: int,
        memory_mb: int,
        disk_gb: int,
        credential_id: uuid.UUID,
        ssh_username: str = "platform",
        network: str | None = None,
        image: str | None = None,
        labels: dict[str, str] | None = None,
        provider_options: dict[str, Any] | None = None,
    ) -> list[tuple[Machine, Operation]]:
        connection = self.get(principal, connection_id)
        cls = self._provider_class(connection.provider_type)
        self._require(cls, ProviderCapability.PROVISION)
        if connection.status is ConnectionStatus.ERROR:
            raise ConflictError(
                f"Connection '{connection.name}' failed validation: {connection.status_message}",
                details={"reason": "not_validated", "status_code": connection.status_code},
            )
        if connection.status is not ConnectionStatus.CONNECTED:
            raise ConflictError(
                f"Connection '{connection.name}' has not passed validation since it was created or changed. "
                "Validate it, then provision.",
                details={"reason": "not_validated", "status_code": None},
            )
        if not names or len(names) > MAX_BATCH:
            raise ValidationFailedError(f"Provision between 1 and {MAX_BATCH} machines at a time")
        if len(set(names)) != len(names):
            raise ValidationFailedError("Machine names must be unique")
        if (
            connection.provider_type.value == "azure"
            and len(names) > 1
            and (provider_options or {}).get("network_interface_id")
        ):
            raise ValidationFailedError("An Azure NIC can attach to one VM; provide a subnet_id for batch provisioning")
        credential = self._ssh_key(principal, credential_id)
        for name in names:
            self._check_new_name(principal, name)

        machines: list[Machine] = []
        for name in names:
            machine = Machine(
                organization_id=principal.organization_id,
                name=name,
                provider_connection_id=connection.id,
                external_id=f"{wf.PENDING_PREFIX}{name}",
                lifecycle_state=MachineLifecycleState.REQUESTED,
                ssh_username=ssh_username,
                access_credential_id=credential.id,
                labels=labels or {},
                provisioned=True,
                requested_spec={"cpu_cores": cpu_cores, "memory_mb": memory_mb, "disk_gb": disk_gb},
            )
            self.session.add(machine)
            machines.append(machine)
        self.session.flush()
        for machine in machines:
            audit.record(
                self.session,
                principal=principal,
                action="machine.provision",
                resource_type="machine",
                resource_id=machine.id,
                resource_name=machine.name,
                details={
                    "connection": connection.name,
                    "provider": connection.provider_type.value,
                    "cpu_cores": cpu_cores,
                    "memory_mb": memory_mb,
                    "disk_gb": disk_gb,
                    "credential": credential.name,
                },
            )
        self.session.commit()
        results = []
        for machine in machines:
            operation = self.operations.submit(
                principal,
                wf.MACHINE_PROVISION,
                {
                    "machine_id": str(machine.id),
                    "machine_name": machine.name,
                    "connection_id": str(connection.id),
                    "credential_id": str(credential.id),
                    "cpu_cores": cpu_cores,
                    "memory_mb": memory_mb,
                    "disk_gb": disk_gb,
                    "ssh_username": ssh_username,
                    "network": network,
                    "image": image,
                    "labels": labels or {},
                    "provider_options": provider_options or {},
                },
            )
            results.append((machine, operation))
        return results

    def import_machine(
        self,
        principal: Principal,
        connection_id: uuid.UUID,
        *,
        external_id: str,
        name: str,
        host: str,
        port: int,
        username: str | None,
        credential_id: uuid.UUID,
        kube_api_host: str | None = None,
        kube_api_port: int | None = None,
    ) -> tuple[Machine, Operation]:
        """Bring a machine the provider already has (found by discovery) into the inventory."""
        connection = self.get(principal, connection_id)
        cls = self._provider_class(connection.provider_type)
        self._require(cls, ProviderCapability.DISCOVER)
        if cls.category.value == "cloud":
            raise CapabilityNotSupportedError(
                "Discovered cloud instances are read-only and cannot be imported through this flow; "
                "platform-provisioned machines are registered automatically"
            )
        self._check_new_name(principal, name)
        if not HOST_RE.match(host):
            raise ValidationFailedError("Host must be a hostname or IP address")
        credential = self.session.get(Credential, credential_id)
        if credential is None or credential.organization_id != principal.organization_id:
            raise ValidationFailedError("Credential not found")
        if credential.kind not in (CredentialKind.SSH_PRIVATE_KEY, CredentialKind.SSH_PASSWORD):
            raise ValidationFailedError("Machines need an SSH private key or SSH password credential")
        if self.session.scalar(
            select(func.count()).where(
                Machine.provider_connection_id == connection.id, Machine.external_id == external_id
            )
        ):
            raise ConflictError(f"{external_id} is already in the inventory")
        found = self._discovered(principal, connection, external_id)
        metadata: dict[str, Any] = {}
        if kube_api_host and kube_api_port:
            metadata = {"kube_api_host": kube_api_host, "kube_api_port": str(kube_api_port)}
        machine = Machine(
            organization_id=principal.organization_id,
            name=name,
            provider_connection_id=connection.id,
            external_id=external_id,
            lifecycle_state=MachineLifecycleState.REQUESTED,
            ssh_host=host,
            ssh_port=port,
            ssh_username=username or credential.public_metadata.get("username") or "platform",
            access_credential_id=credential.id,
            # Lifecycle control (power, network, destroy) only for a machine that carried the
            # platform's ownership marker in the discovery result; the provider re-checks the
            # marker before deleting anything. Anything else is only inspected and used over SSH.
            provisioned=bool(found.get("managed")),
            provider_metadata=metadata,
        )
        self.session.add(machine)
        self.session.flush()
        audit.record(
            self.session,
            principal=principal,
            action="machine.import",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=name,
            details={
                "connection": connection.name,
                "external_id": external_id,
                "address": f"{host}:{port}",
                "ownership_marker": bool(found.get("managed")),
                "discovery_operation_id": found["operation_id"],
            },
        )
        self.session.commit()
        operation = self.operations.submit(
            principal, MACHINE_INSPECT, {"machine_id": str(machine.id), "machine_name": name}
        )
        return machine, operation

    def _discovered(self, principal: Principal, connection: ProviderConnection, external_id: str) -> dict[str, Any]:
        """The machine's entry in the connection's latest discovery, checked before an import.

        Import takes what it trusts (the machine exists, can be imported, and whether it carries
        the platform's ownership marker) from the server's own discovery result, never from the
        request. A discovery made before the connection's identity last changed does not count.
        """
        latest = self.session.scalars(
            select(Operation)
            .where(
                Operation.organization_id == principal.organization_id,
                Operation.type == wf.PROVIDER_DISCOVER,
                Operation.target_type == "provider_connection",
                Operation.target_id == str(connection.id),
                Operation.status == OperationStatus.SUCCEEDED,
            )
            .order_by(Operation.created_at.desc())
            .limit(1)
        ).first()
        identity = wf.configured_identity(connection)
        result = (latest.result or {}) if latest else {}
        if latest is None or result.get("identity", identity) != identity:
            raise ConflictError(
                f"Discover machines on '{connection.name}' first: an import uses the latest discovery result"
                + (" made with the connection's current endpoint and account." if latest else "."),
                details={"reason": "not_discovered"},
            )
        entry = next((m for m in result.get("machines", []) if m.get("external_id") == external_id), None)
        if entry is None:
            raise ConflictError(
                f"{external_id} was not in the latest discovery of '{connection.name}'. Discover again, then import.",
                details={"reason": "not_discovered", "operation_id": str(latest.id)},
            )
        if not entry.get("importable", True):
            raise ConflictError(
                f"{external_id} cannot be imported (for example a template or a read-only cloud instance)",
                details={"reason": "not_importable"},
            )
        return {**entry, "operation_id": str(latest.id)}

    def _managed_machine(self, principal: Principal, machine_id: uuid.UUID) -> tuple[Machine, ProviderConnection]:
        machine = MachineService(self.session, self.operations).get(principal, machine_id)
        connection = self.session.get(ProviderConnection, machine.provider_connection_id)
        assert connection is not None
        return machine, connection

    def power(
        self, principal: Principal, machine_id: uuid.UUID, action: PowerAction, *, confirm: str | None
    ) -> Operation:
        machine, connection = self._managed_machine(principal, machine_id)
        cls = provider_registry.get_class(connection.provider_type)
        self._require(cls, ProviderCapability.POWER)
        if not machine.provisioned:
            raise _not_owned(machine, "powered on, off or restarted")
        if machine.external_id.startswith(wf.PENDING_PREFIX):
            raise ConflictError("The machine has not been created yet")
        cluster, _role = MachineService(self.session, self.operations).assignment(machine.id)
        if action is not PowerAction.START and cluster and confirm != machine.name:
            raise ConfirmationRequiredError(
                f"{machine.name} is a node of cluster '{cluster}'; stopping or rebooting it interrupts its workloads. "
                "Repeat the machine name to confirm.",
                details={"expected_confirmation": machine.name},
            )
        audit.record(
            self.session,
            principal=principal,
            action=f"machine.power.{action.value}",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=machine.name,
            details={"connection": connection.name},
        )
        self.session.commit()
        return self.operations.submit(
            principal,
            wf.MACHINE_POWER,
            {
                "machine_id": str(machine.id),
                "machine_name": machine.name,
                "connection_id": str(connection.id),
                "action": action.value,
            },
        )

    def configure_network(
        self, principal: Principal, machine_id: uuid.UUID, request, *, confirm: str | None
    ) -> Operation:
        machine, connection = self._managed_machine(principal, machine_id)
        self._require(provider_registry.get_class(connection.provider_type), ProviderCapability.NETWORK)
        if not machine.provisioned:
            raise _not_owned(machine, "reconfigured")
        if machine.external_id.startswith(wf.PENDING_PREFIX):
            raise ConflictError("The machine has not been created yet")
        if confirm != machine.name:
            raise ConfirmationRequiredError(
                "Network changes may interrupt SSH and cluster traffic. Repeat the machine name to confirm.",
                details={"expected_confirmation": machine.name},
            )
        audit.record(
            self.session,
            principal=principal,
            action="machine.network",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=machine.name,
            details={"network": request.network},
        )
        self.session.commit()
        return self.operations.submit(
            principal,
            wf.MACHINE_NETWORK,
            {
                "machine_id": str(machine.id),
                "machine_name": machine.name,
                "connection_id": str(connection.id),
                "request": request.model_dump(mode="json"),
            },
        )

    def destroy(self, principal: Principal, machine_id: uuid.UUID, *, confirm: str | None) -> Operation:
        machine, connection = self._managed_machine(principal, machine_id)
        cls = provider_registry.get_class(connection.provider_type)
        self._require(cls, ProviderCapability.DELETE)
        if not machine.provisioned:
            raise ConflictError(
                "This machine was not created by the platform, so it cannot be destroyed from here. "
                "Remove it from the inventory instead."
            )
        cluster_id, cluster, role = MachineService(self.session, self.operations).cluster_ref(machine.id)
        if cluster_id is not None:
            raise cluster_member_conflict(machine.name, cluster_id, cluster, role, "destroyed")
        if confirm != machine.name:
            raise ConfirmationRequiredError(
                "Destroying a machine deletes it and its disks at the provider. Repeat its name to confirm.",
                details={"expected_confirmation": machine.name},
            )
        audit.record(
            self.session,
            principal=principal,
            action="machine.destroy",
            resource_type="machine",
            resource_id=machine.id,
            resource_name=machine.name,
            details={"connection": connection.name, "external_id": machine.external_id},
        )
        self.session.commit()
        return self.operations.submit(
            principal,
            wf.MACHINE_DEPROVISION,
            {"machine_id": str(machine.id), "machine_name": machine.name, "connection_id": str(connection.id)},
            confirm=confirm,
        )

    def scan_network(
        self, principal: Principal, *, ranges: list[str], ports: list[int], timeout_seconds: float
    ) -> Operation:
        from app.core.config import get_settings
        from app.modules.infrastructure import discovery

        settings = get_settings()
        cleaned = [r.strip() for r in ranges if r.strip()]
        addresses = discovery.parse_targets(cleaned, allow_public=settings.discovery_allow_public_ranges)
        probes = len(addresses) * len(ports)
        if probes > discovery.MAX_PROBES:
            raise ValidationFailedError(
                f"Scan too large: {len(addresses)} addresses on {len(ports)} port(s) make {probes} probes "
                f"(max {discovery.MAX_PROBES})"
            )
        # One user's scans at once are limited; the lock makes concurrent requests take turns.
        lock = int.from_bytes(hashlib.sha256(f"discovery:{principal.subject}".encode()).digest()[:8], "big") >> 1
        self.session.execute(select(func.pg_advisory_xact_lock(lock)))
        running = self.session.scalars(
            select(Operation)
            .where(
                Operation.organization_id == principal.organization_id,
                Operation.type == wf.NETWORK_DISCOVER,
                Operation.requested_by_subject == principal.subject,
                Operation.status.in_(ACTIVE_OPERATION_STATUSES),
            )
            .order_by(Operation.created_at)
        ).all()
        if len(running) >= settings.discovery_scans_per_user:
            first = running[0]
            limit = settings.discovery_scans_per_user
            raise ConflictError(
                f"You already have {'a scan' if limit == 1 else f'{len(running)} scans'} running "
                f'("{first.title}"). Wait for it to finish or cancel it, then start another '
                f"(limit: {limit} running scan{'' if limit == 1 else 's'} per user).",
                details={
                    "reason": "scan_limit",
                    "limit": limit,
                    "operation_id": str(first.id),
                    "operation_title": first.title,
                },
            )
        audit.record(
            self.session,
            principal=principal,
            action="network.discover",
            resource_type="network",
            resource_name=", ".join(cleaned)[:255],
            details={
                "ranges": cleaned,
                "addresses": len(addresses),
                "ports": ports,
                "probes": probes,
                "timeout_seconds": timeout_seconds,
                "public_ranges_allowed": settings.discovery_allow_public_ranges,
            },
        )
        # Submitting commits the audit record and the operation together, releasing the lock.
        return self.operations.submit(
            principal,
            wf.NETWORK_DISCOVER,
            {"ranges": cleaned, "ports": ports, "timeout_seconds": timeout_seconds},
        )

    @staticmethod
    def discovery_limits() -> dict[str, object]:
        """The bounds a network scan runs under, for the UI to show before a scan."""
        from app.core.config import get_settings
        from app.modules.infrastructure import discovery

        settings = get_settings()
        return {
            "max_probes": discovery.MAX_PROBES,
            "max_ranges": discovery.MAX_RANGES,
            "max_ports": discovery.MAX_PORTS,
            "default_ports": [22],
            "timeout_seconds": {
                "min": discovery.TIMEOUT_RANGE[0],
                "max": discovery.TIMEOUT_RANGE[1],
                "default": discovery.DEFAULT_TIMEOUT,
            },
            "concurrency": settings.discovery_concurrency,
            "scans_per_user": settings.discovery_scans_per_user,
            "public_ranges_allowed": settings.discovery_allow_public_ranges,
            "credentials_sent": False,
        }
