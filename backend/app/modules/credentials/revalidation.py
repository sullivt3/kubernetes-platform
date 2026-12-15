"""Re-check everything that uses a credential, typically right after its secret was replaced.

Each user is re-checked with its own existing, tracked operation:
- a machine: inspection (logs in over SSH with the pinned host key; never trusts a new key);
- a provider connection: connection validation;
- a cluster: the connection test.

Each operation records its own result where the credential view reads it (machine
connectivity, connection status, cluster health), so a failed re-validation shows as
``failing``. Notification destinations cannot be re-checked here: a changed secret needs a
person to review the destination again.

Nothing is decrypted in the API process. A user that cannot be checked now (an operation is
already running on it, or its provider cannot validate) is reported as skipped with the reason.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from app.core.errors import PlatformError
from app.core.principal import Principal
from app.modules.auditing import service as audit
from app.modules.credentials.models import Credential
from app.modules.credentials.usage import Usage, UsageKind
from app.modules.organizations.policy import require

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.modules.infrastructure.connections import ProviderConnectionService
    from app.modules.infrastructure.service import MachineService
    from app.modules.kubernetes.service import KubernetesService
    from app.orchestration.models import Operation

PERMISSION = {
    UsageKind.MACHINE: "infrastructure.write",
    UsageKind.PROVIDER_CONNECTION: "infrastructure.write",
    UsageKind.CLUSTER: "clusters.write",
}


def revalidate(
    session: Session,
    principal: Principal,
    credential: Credential,
    usages: list[Usage],
    *,
    machines: MachineService,
    connections: ProviderConnectionService,
    kubernetes: KubernetesService,
) -> list[dict[str, Any]]:
    # Permissions first, so a partial run never happens because of a missing role.
    for kind in {u.kind for u in usages if u.revalidatable}:
        require(principal, PERMISSION[kind])
    results: list[dict[str, Any]] = []
    for usage in usages:
        entry: dict[str, Any] = {"kind": usage.kind.value, "id": usage.id, "name": usage.name}
        if not usage.revalidatable:
            results.append({**entry, "status": "skipped", "reason": "Review the destination again in the cluster"})
            continue
        try:
            operation = _submit(usage, principal, machines, connections, kubernetes)
        except PlatformError as exc:
            session.rollback()
            results.append({**entry, "status": "skipped", "reason": exc.message})
            continue
        results.append({**entry, "status": "started", "operation_id": operation.id})
    audit.record(
        session,
        principal=principal,
        action="credential.revalidate",
        resource_type="credential",
        resource_id=credential.id,
        resource_name=credential.name,
        details={
            "started": [f"{r['kind']}:{r['name']}" for r in results if r["status"] == "started"],
            "skipped": [f"{r['kind']}:{r['name']}" for r in results if r["status"] == "skipped"],
        },
    )
    session.commit()
    return results


def _submit(
    usage: Usage,
    principal: Principal,
    machines: MachineService,
    connections: ProviderConnectionService,
    kubernetes: KubernetesService,
) -> Operation:
    target: uuid.UUID = usage.id
    if usage.kind is UsageKind.MACHINE:
        return machines.inspect(principal, target, accept_new_host_key=False, confirm=None)
    if usage.kind is UsageKind.PROVIDER_CONNECTION:
        return connections.validate(principal, target)
    return kubernetes.connect(principal, target)
