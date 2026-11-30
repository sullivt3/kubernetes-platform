import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonDict, OrganizationScoped, Timestamps, UUIDPrimaryKey


class CustomWorkflow(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "custom_workflows"
    cluster_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clusters.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(63))
    generation: Mapped[int] = mapped_column(default=1)
    step_count: Mapped[int]
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)


class WorkflowSchedule(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "workflow_schedules"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("custom_workflows.id", ondelete="CASCADE"), unique=True)
    revision: Mapped[int] = mapped_column(default=1)
    enabled: Mapped[bool] = mapped_column(default=True)
    generation: Mapped[int]
    approved_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    rule: Mapped[JsonDict]
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    next_run_at: Mapped[datetime | None] = mapped_column(index=True)
    last_operation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operations.id", ondelete="SET NULL"))
    observation: Mapped[JsonDict] = mapped_column(default=dict)
