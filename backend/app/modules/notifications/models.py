"""Durable, tenant-scoped notification destinations and delivery outbox."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonDict, OrganizationScoped, Timestamps, UUIDPrimaryKey


class NotificationDestination(UUIDPrimaryKey, Timestamps, OrganizationScoped, Base):
    __tablename__ = "notification_destinations"
    __table_args__ = (UniqueConstraint("cluster_id", "name"),)
    cluster_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clusters.id", ondelete="CASCADE"), index=True)
    credential_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("credentials.id", ondelete="SET NULL"))
    credential_fingerprint: Mapped[str | None] = mapped_column(String(64))
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(63))
    revision: Mapped[uuid.UUID]
    enabled: Mapped[bool] = mapped_column(default=False)
    summary: Mapped[JsonDict]
    observation: Mapped[JsonDict] = mapped_column(default=dict)
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    last_attempt_at: Mapped[datetime | None]
    rate_window_start: Mapped[datetime | None]
    rate_attempts: Mapped[int] = mapped_column(default=0)
    last_scan_at: Mapped[datetime | None]
    scan_status: Mapped[str] = mapped_column(String(32), default="not_checked")


class NotificationDelivery(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "notification_deliveries"
    __table_args__ = (UniqueConstraint("destination_id", "revision", "event_key"),)
    destination_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("notification_destinations.id", ondelete="CASCADE"), index=True
    )
    revision: Mapped[uuid.UUID]
    event_key: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    attempts: Mapped[int] = mapped_column(default=0)
    available_at: Mapped[datetime]
    claimed_at: Mapped[datetime | None]
    completed_at: Mapped[datetime | None]
    error_code: Mapped[str | None] = mapped_column(String(48))
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
