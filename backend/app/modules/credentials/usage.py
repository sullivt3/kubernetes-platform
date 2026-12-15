"""Where each credential is used, and whether those users can still use it.

A credential is referenced by machines (SSH access), provider connections, clusters
(kubeconfig) and cluster notification destinations. Each user already records its last
check: machine connectivity, connection validation, cluster health, or the fingerprint of
the secret a notification destination was approved with. This module reads those records;
it never decrypts anything.

States, per user:
- ``ok``: the last check after the latest rotation succeeded.
- ``failing``: the last check was refused because of the credential (SSH login refused,
  provider validation failed, Kubernetes API rejected the credentials).
- ``needs_check``: the secret was replaced after the last check, or a notification
  destination must be reviewed again.
- ``unchecked``: never checked, or the last check is too old to trust.
- ``other_issue``: the last check failed for a reason that is not the credential
  (unreachable, changed host key, network error).
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.cluster_lifecycle.models import Cluster
from app.modules.credentials.models import Credential
from app.modules.infrastructure.health import observed_connectivity
from app.modules.infrastructure.models import ConnectionStatus, Machine, MachineConnectivity, ProviderConnection
from app.modules.notifications.models import NotificationDestination


class UsageKind(StrEnum):
    MACHINE = "machine"
    PROVIDER_CONNECTION = "provider_connection"
    CLUSTER = "cluster"
    NOTIFICATION_DESTINATION = "notification_destination"


class UsageState(StrEnum):
    OK = "ok"
    FAILING = "failing"
    NEEDS_CHECK = "needs_check"
    UNCHECKED = "unchecked"
    OTHER_ISSUE = "other_issue"


# Kubernetes rejected the identity (401) or it lacks permission (403): both are about the credential.
AUTH_CATEGORIES = {"authentication", "permission"}

LABEL = {
    UsageKind.MACHINE: "machine",
    UsageKind.PROVIDER_CONNECTION: "provider connection",
    UsageKind.CLUSTER: "cluster",
    UsageKind.NOTIFICATION_DESTINATION: "notification destination",
}


@dataclass
class Usage:
    kind: UsageKind
    id: uuid.UUID
    name: str
    project_id: uuid.UUID | None
    state: UsageState
    message: str | None
    checked_at: datetime | None
    # Whether the platform can re-check this user on request (machines, connections, clusters).
    revalidatable: bool
    # For notification destinations: the cluster that owns them (for links).
    cluster_id: uuid.UUID | None = None
    cluster_name: str | None = None

    @property
    def label(self) -> str:
        return f"{LABEL[self.kind]} '{self.name}'"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "id": self.id,
            "name": self.name,
            "project_id": self.project_id,
            "state": self.state.value,
            "message": self.message,
            "checked_at": self.checked_at,
            "revalidatable": self.revalidatable,
            "cluster_id": self.cluster_id,
            "cluster_name": self.cluster_name,
        }


def _parse(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _rotated_since(credential: Credential, checked_at: datetime | None) -> bool:
    return credential.rotated_at is not None and (checked_at is None or checked_at < credential.rotated_at)


def _machine(credential: Credential, machine: Machine) -> Usage:
    checked = machine.connectivity_checked_at
    observed = observed_connectivity(machine)
    message = machine.connectivity_error
    if _rotated_since(credential, checked):
        state, message = UsageState.NEEDS_CHECK, "The secret was replaced after the last check"
    elif observed is MachineConnectivity.REACHABLE:
        state = UsageState.OK
    elif observed is MachineConnectivity.AUTH_FAILED:
        state = UsageState.FAILING
    elif observed is MachineConnectivity.UNKNOWN:
        state, message = UsageState.UNCHECKED, None
    else:  # unreachable or host key changed: not the credential's fault
        state = UsageState.OTHER_ISSUE
        message = message or observed.value.replace("_", " ")
    return Usage(UsageKind.MACHINE, machine.id, machine.name, machine.project_id, state, message, checked, True)


def _connection(credential: Credential, connection: ProviderConnection) -> Usage:
    checked = connection.last_validated_at
    message = connection.status_message
    if _rotated_since(credential, checked):
        state, message = UsageState.NEEDS_CHECK, "The secret was replaced after the last validation"
    elif connection.status is ConnectionStatus.CONNECTED:
        state = UsageState.OK
    elif connection.status is ConnectionStatus.ERROR:
        state = UsageState.FAILING
    else:
        state, message = UsageState.UNCHECKED, None
    return Usage(
        UsageKind.PROVIDER_CONNECTION,
        connection.id,
        connection.name,
        connection.project_id,
        state,
        message,
        checked,
        True,
    )


def _cluster(credential: Credential, cluster: Cluster) -> Usage:
    detail = cluster.status_detail or {}
    error = detail.get("health_error") or {}
    checked = (
        _parse(error.get("observed_at")) or _parse(detail.get("observed_at")) or _parse(detail.get("attempted_at"))
    )
    message = error.get("message")
    if error.get("code") == "credentials_updated" or _rotated_since(credential, checked):
        state, message = UsageState.NEEDS_CHECK, "The secret was replaced; test the connection"
    elif error:
        refused = error.get("code") == "cluster_auth_failed" or error.get("category") in AUTH_CATEGORIES
        state = UsageState.FAILING if refused else UsageState.OTHER_ISSUE
    elif detail.get("health"):
        state = UsageState.OK
    else:
        state = UsageState.UNCHECKED
    return Usage(UsageKind.CLUSTER, cluster.id, cluster.name, cluster.project_id, state, message, checked, True)


def _destination(credential: Credential, destination: NotificationDestination, cluster_name: str | None) -> Usage:
    current = hashlib.sha256(credential.ciphertext).hexdigest()
    if destination.credential_fingerprint and destination.credential_fingerprint != current:
        state = UsageState.NEEDS_CHECK
        message = "The secret changed after approval; review the destination again before it delivers"
    else:
        state, message = UsageState.OK, None
    return Usage(
        UsageKind.NOTIFICATION_DESTINATION,
        destination.id,
        destination.name,
        destination.project_id,
        state,
        message,
        None,
        False,
        cluster_id=destination.cluster_id,
        cluster_name=cluster_name,
    )


def usages_for(session: Session, credentials: Iterable[Credential]) -> dict[uuid.UUID, list[Usage]]:
    """Every user of each credential, with its state. Reads through the caller's (scoped) session."""
    by_id = {c.id: c for c in credentials}
    result: dict[uuid.UUID, list[Usage]] = {cid: [] for cid in by_id}
    if not by_id:
        return result
    ids = list(by_id)
    for connection in session.scalars(
        select(ProviderConnection).where(ProviderConnection.credential_id.in_(ids)).order_by(ProviderConnection.name)
    ):
        assert connection.credential_id is not None
        result[connection.credential_id].append(_connection(by_id[connection.credential_id], connection))
    for machine in session.scalars(select(Machine).where(Machine.access_credential_id.in_(ids)).order_by(Machine.name)):
        assert machine.access_credential_id is not None
        result[machine.access_credential_id].append(_machine(by_id[machine.access_credential_id], machine))
    for cluster in session.scalars(select(Cluster).where(Cluster.access_credential_id.in_(ids)).order_by(Cluster.name)):
        assert cluster.access_credential_id is not None
        result[cluster.access_credential_id].append(_cluster(by_id[cluster.access_credential_id], cluster))
    for destination, cluster_name in session.execute(
        select(NotificationDestination, Cluster.name)
        .join(Cluster, Cluster.id == NotificationDestination.cluster_id)
        .where(NotificationDestination.credential_id.in_(ids))
        .order_by(NotificationDestination.name)
    ).all():
        assert destination.credential_id is not None
        result[destination.credential_id].append(
            _destination(by_id[destination.credential_id], destination, cluster_name)
        )
    return result


def summarize(usages: list[Usage]) -> dict[str, int]:
    return {
        "total": len(usages),
        "failing": sum(u.state is UsageState.FAILING for u in usages),
        "needs_check": sum(u.state is UsageState.NEEDS_CHECK for u in usages),
    }
