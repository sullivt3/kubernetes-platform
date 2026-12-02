"""Reviewed notification destinations and durable delivery outbox."""

from alembic import op
from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.sql import func

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "notification_destinations",
        Column("id", UUID, primary_key=True),
        Column("organization_id", UUID, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        Column("project_id", UUID, ForeignKey("projects.id", ondelete="RESTRICT")),
        Column("cluster_id", UUID, ForeignKey("clusters.id", ondelete="CASCADE"), nullable=False),
        Column("credential_id", UUID, ForeignKey("credentials.id", ondelete="SET NULL")),
        Column("credential_fingerprint", String(64)),
        Column("approved_by_id", UUID, ForeignKey("users.id", ondelete="SET NULL")),
        Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
        Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
        Column("name", String(63), nullable=False),
        Column("revision", UUID, nullable=False),
        Column("enabled", Boolean, nullable=False),
        Column("summary", JSONB, nullable=False),
        Column("observation", JSONB, nullable=False),
        Column("key_id", String(64), nullable=False),
        Column("ciphertext", LargeBinary, nullable=False),
        Column("last_attempt_at", DateTime(timezone=True)),
        Column("rate_window_start", DateTime(timezone=True)),
        Column("rate_attempts", Integer, nullable=False),
        Column("last_scan_at", DateTime(timezone=True)),
        Column("scan_status", String(32), nullable=False),
        UniqueConstraint("cluster_id", "name"),
    )
    for key in ["organization_id", "project_id", "cluster_id"]:
        op.create_index("ix_notification_destinations_" + key, "notification_destinations", [key])
    op.create_table(
        "notification_deliveries",
        Column("id", UUID, primary_key=True),
        Column("destination_id", UUID, ForeignKey("notification_destinations.id", ondelete="CASCADE"), nullable=False),
        Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
        Column("updated_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
        Column("revision", UUID, nullable=False),
        Column("event_key", String(128), nullable=False),
        Column("kind", String(16), nullable=False),
        Column("status", String(16), nullable=False),
        Column("attempts", Integer, nullable=False),
        Column("available_at", DateTime(timezone=True), nullable=False),
        Column("claimed_at", DateTime(timezone=True)),
        Column("completed_at", DateTime(timezone=True)),
        Column("error_code", String(48)),
        Column("key_id", String(64), nullable=False),
        Column("ciphertext", LargeBinary, nullable=False),
        UniqueConstraint("destination_id", "revision", "event_key"),
    )
    op.create_index("ix_notification_deliveries_destination_id", "notification_deliveries", ["destination_id"])


def downgrade():
    op.drop_table("notification_deliveries")
    op.drop_table("notification_destinations")
