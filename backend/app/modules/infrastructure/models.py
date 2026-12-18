"""Infrastructure inventory: provider connections and machines.

This module knows NOTHING about Kubernetes. A machine is a compute resource with
an operating system that the platform can reach; which cluster (if any) it serves
is recorded by the cluster_lifecycle module (``ClusterMachine``). Keeping this
boundary lets the same machine inventory feed kubeadm, K3s, RKE2 or nothing at all.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonDict, JsonList, OrganizationScoped, Timestamps, UUIDPrimaryKey, str_enum
from app.modules.providers.types import ProviderType


class ConnectionStatus(StrEnum):
    UNKNOWN = "unknown"
    CONNECTED = "connected"
    ERROR = "error"


class ValidationFailure(StrEnum):
    """Why a provider connection's validation failed (``ProviderConnection.status_code``)."""

    AUTH_FAILED = "auth_failed"  # the provider refused the credential or its permissions
    TLS_FAILED = "tls_failed"  # the endpoint's certificate did not verify (CA or pin)
    UNREACHABLE = "unreachable"  # no answer: address, port, DNS, firewall or proxy
    REJECTED = "rejected"  # reached and authenticated, but not usable (node offline, bad template...)
    IDENTITY_CHANGED = "identity_changed"  # now reaches another account/project/engine than its machines
    FAILED = "failed"  # any other provider error


class ProviderConnection(UUIDPrimaryKey, Timestamps, OrganizationScoped, Base):
    """A configured instance of an infrastructure provider (e.g. "Proxmox lab", "AWS us-east-1")."""

    __tablename__ = "provider_connections"
    # Names are unique within a project; rows without a project form one organization-level group.
    __table_args__ = (UniqueConstraint("organization_id", "project_id", "name", postgresql_nulls_not_distinct=True),)

    name: Mapped[str] = mapped_column(String(128))
    provider_type: Mapped[ProviderType] = mapped_column(str_enum(ProviderType))
    # Non-secret configuration, validated against the provider's config schema.
    config: Mapped[JsonDict] = mapped_column(default=dict)
    credential_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("credentials.id", ondelete="RESTRICT"))
    status: Mapped[ConnectionStatus] = mapped_column(str_enum(ConnectionStatus), default=ConnectionStatus.UNKNOWN)
    status_message: Mapped[str | None] = mapped_column(Text)
    # Why the last validation failed (ValidationFailure); NULL when it passed or never ran.
    status_code: Mapped[str | None] = mapped_column(String(32))
    last_validated_at: Mapped[datetime | None]
    # What the last successful validation reached (provider ``identity_details``), compared on
    # every later validation while the connection owns machines.
    validated_identity: Mapped[JsonDict | None]


class MachineLifecycleState(StrEnum):
    REQUESTED = "requested"  # recorded, provisioning not started
    PROVISIONING = "provisioning"
    READY = "ready"  # exists and is reachable
    UNREACHABLE = "unreachable"
    ERROR = "error"
    DEPROVISIONING = "deprovisioning"
    DELETED = "deleted"


class PowerState(StrEnum):
    UNKNOWN = "unknown"
    RUNNING = "running"
    STOPPED = "stopped"
    SUSPENDED = "suspended"


class MachineConnectivity(StrEnum):
    UNKNOWN = "unknown"
    REACHABLE = "reachable"
    UNREACHABLE = "unreachable"
    # The server presented a key other than the pinned one (rebuilt host or interception).
    HOST_KEY_CHANGED = "host_key_changed"
    # Reached and key verified, but the saved credential was refused.
    AUTH_FAILED = "auth_failed"


class ConnectivitySource(StrEnum):
    MONITOR = "monitor"  # the periodic background probe (authenticated `true`, never trusts a key)
    OPERATION = "operation"  # an operation that connected (inspection, cluster steps); see its id


class InspectionStatus(StrEnum):
    SUCCEEDED = "succeeded"  # every required fact was read
    PARTIAL = "partial"  # the script ran but some facts could not be read; those checks say so
    FAILED = "failed"  # nothing was read (unreachable, refused, script error); facts are older


class HostKeyTrust(StrEnum):
    FIRST_USE = "first_use"  # accepted on first contact without prior verification
    VERIFIED = "verified"  # matched the fingerprint given at registration
    RETRUSTED = "retrusted"  # a changed key explicitly accepted by fingerprint


class Machine(UUIDPrimaryKey, Timestamps, OrganizationScoped, Base):
    """A physical server, VM or cloud instance under platform management."""

    __tablename__ = "machines"
    __table_args__ = (UniqueConstraint("provider_connection_id", "external_id"),)

    name: Mapped[str] = mapped_column(String(255))
    provider_connection_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("provider_connections.id", ondelete="RESTRICT"), index=True
    )
    # Identifier within the provider (VMID, instance ID, hostname for SSH hosts...).
    external_id: Mapped[str] = mapped_column(String(255))
    lifecycle_state: Mapped[MachineLifecycleState] = mapped_column(
        str_enum(MachineLifecycleState), default=MachineLifecycleState.REQUESTED
    )
    power_state: Mapped[PowerState] = mapped_column(str_enum(PowerState), default=PowerState.UNKNOWN)
    # When the provider last reported power_state (provisioning, address wait, a power action or a
    # provider check).
    power_observed_at: Mapped[datetime | None]
    # The last comparison with the provider (provider_check.py): when, and what needs attention
    # as [{code, message}] ([] when nothing). NULL until the first check.
    provider_checked_at: Mapped[datetime | None]
    provider_problems: Mapped[JsonList | None]

    # [{"type": "internal"|"external", "address": "10.0.0.5"}]
    addresses: Mapped[JsonList] = mapped_column(default=list)
    ssh_host: Mapped[str | None] = mapped_column(String(255))
    ssh_port: Mapped[int] = mapped_column(default=22)
    ssh_username: Mapped[str | None] = mapped_column(String(64))
    access_credential_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("credentials.id", ondelete="RESTRICT"))

    # Pinned SSH host key (trust-on-first-use, then strictly verified).
    host_key_type: Mapped[str | None] = mapped_column(String(64))
    host_key_data: Mapped[str | None] = mapped_column(Text)
    host_key_fingerprint: Mapped[str | None] = mapped_column(String(128))
    # How and when the pinned key was trusted.
    host_key_trust: Mapped[HostKeyTrust | None] = mapped_column(str_enum(HostKeyTrust, 16))
    host_key_trusted_at: Mapped[datetime | None]
    # Fingerprint given at registration; the first contact must present exactly this key.
    host_key_expected_fingerprint: Mapped[str | None] = mapped_column(String(128))
    # The last different key a server presented instead of the pinned one, and when.
    host_key_presented_fingerprint: Mapped[str | None] = mapped_column(String(128))
    host_key_presented_at: Mapped[datetime | None]

    # Observed facts, refreshed by inspection operations.
    os_info: Mapped[JsonDict] = mapped_column(default=dict)
    hardware: Mapped[JsonDict] = mapped_column(default=dict)
    # Prerequisite checks: [{"key", "label", "status": pass|warn|fail, "message"}]
    checks: Mapped[JsonList] = mapped_column(default=list)
    labels: Mapped[JsonDict] = mapped_column(default=dict)

    # Created (and destroyable) by the platform through its provider, as opposed to a
    # server that existed before and was only registered.
    provisioned: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Size requested at provisioning time: {"cpu_cores", "memory_mb", "disk_gb"}.
    requested_spec: Mapped[JsonDict] = mapped_column(default=dict, server_default="{}")
    # Non-secret provider facts (VMID, container ID, published Kubernetes API endpoint...).
    provider_metadata: Mapped[JsonDict] = mapped_column(default=dict, server_default="{}")
    last_error: Mapped[str | None] = mapped_column(Text)
    last_seen_at: Mapped[datetime | None]
    connectivity_status: Mapped[MachineConnectivity] = mapped_column(
        str_enum(MachineConnectivity, 16), default=MachineConnectivity.UNKNOWN, server_default="unknown"
    )
    connectivity_checked_at: Mapped[datetime | None]
    connectivity_error: Mapped[str | None] = mapped_column(Text)
    # Which check produced the connectivity result above, and for an operation, which one.
    connectivity_source: Mapped[ConnectivitySource | None] = mapped_column(str_enum(ConnectivitySource, 16))
    connectivity_operation_id: Mapped[uuid.UUID | None]
    # When the facts above were read (the latest successful or partial inspection).
    inspected_at: Mapped[datetime | None]
    # The latest inspection attempt and its outcome, which may be newer than the facts.
    inspection_status: Mapped[InspectionStatus | None] = mapped_column(str_enum(InspectionStatus, 16))
    inspection_attempted_at: Mapped[datetime | None]
    inspection_error: Mapped[str | None] = mapped_column(Text)
    # What differed from the previous inspection: [{kind: fact|check, key, label, before, after, reason?}]
    inspection_changes: Mapped[JsonList] = mapped_column(default=list, server_default="[]")
