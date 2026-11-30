"""Tenant-scoped applications and encrypted immutable revision reviews."""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, JsonDict, OrganizationScoped, Timestamps, UUIDPrimaryKey


class GitOpsApplication(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "gitops_applications"
    cluster_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clusters.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(63))
    configuration: Mapped[JsonDict]
    generation: Mapped[int] = mapped_column(default=1)
    key_id: Mapped[str | None] = mapped_column(String(64))
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    observation: Mapped[JsonDict] = mapped_column(default=dict)
    inventory: Mapped[JsonDict] = mapped_column(default=dict)
    automation: Mapped[JsonDict] = mapped_column(default=dict, server_default="{}")
    next_reconcile_at: Mapped[datetime | None] = mapped_column(index=True)


class GitOpsReview(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "gitops_reviews"
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gitops_applications.id", ondelete="CASCADE"), index=True
    )
    generation: Mapped[int]
    created_by: Mapped[str] = mapped_column(String(255))
    commit_sha: Mapped[str] = mapped_column(String(64))
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    summary: Mapped[JsonDict]
    expires_at: Mapped[datetime]
    approved_at: Mapped[datetime | None]
    operation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("operations.id", ondelete="SET NULL"))


class GitOpsWebhook(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "gitops_webhooks"
    application_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gitops_applications.id", ondelete="CASCADE"), unique=True
    )
    provider: Mapped[str] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(default=True)
    key_id: Mapped[str] = mapped_column(String(64))
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)


class GitOpsWebhookReceipt(Base):
    __tablename__ = "gitops_webhook_receipts"
    __table_args__ = (UniqueConstraint("hook_id", "payload_hash"),)
    hook_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gitops_webhooks.id", ondelete="CASCADE"), primary_key=True)
    delivery_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    payload_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(index=True)


class GitOpsController(UUIDPrimaryKey, OrganizationScoped, Timestamps, Base):
    __tablename__ = "gitops_controllers"
    __table_args__ = (UniqueConstraint("cluster_id", "target_namespace"),)
    cluster_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clusters.id", ondelete="CASCADE"), index=True)
    engine: Mapped[str] = mapped_column(String(16))
    namespace: Mapped[str] = mapped_column(String(63))
    name: Mapped[str] = mapped_column(String(253))
    uid: Mapped[str] = mapped_column(String(128))
    target_namespace: Mapped[str] = mapped_column(String(63))
