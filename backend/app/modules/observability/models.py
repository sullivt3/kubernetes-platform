"""Explicit, encrypted recurring cold-backup authority."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonDict, OrganizationScoped, Timestamps, UUIDPrimaryKey


class ObservabilitySchedule(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "observability_schedules"
    __table_args__ = (UniqueConstraint("cluster_id", "namespace"),)

    cluster_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clusters.id", ondelete="CASCADE"), index=True)
    namespace: Mapped[str] = mapped_column(String(63))
    revision: Mapped[int] = mapped_column(default=1)
    enabled: Mapped[bool] = mapped_column(default=True)
    approved_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    rule: Mapped[JsonDict]
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    rpo_hours: Mapped[int]
    next_run_at: Mapped[datetime | None] = mapped_column(index=True)
    last_operation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operations.id", ondelete="SET NULL"))
    last_completed_operation_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("operations.id", ondelete="SET NULL")
    )
    observation: Mapped[JsonDict] = mapped_column(default=dict)
