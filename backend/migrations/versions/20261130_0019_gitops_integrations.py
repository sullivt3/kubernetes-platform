"""Encrypted webhook secrets, replay receipts and external controller reservations."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def scoped():
    return [
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("organization_id", sa.UUID(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("project_id", sa.UUID(), sa.ForeignKey("projects.id", ondelete="RESTRICT")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def upgrade():
    op.create_table(
        "gitops_webhooks",
        *scoped(),
        sa.Column(
            "application_id",
            sa.UUID(),
            sa.ForeignKey("gitops_applications.id", ondelete="CASCADE"),
            unique=True,
            nullable=False,
        ),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("key_id", sa.String(64), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "gitops_webhook_receipts",
        sa.Column("hook_id", sa.UUID(), sa.ForeignKey("gitops_webhooks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("delivery_id", sa.String(128), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("hook_id", "payload_hash"),
    )
    op.create_index("ix_gitops_webhook_receipts_created_at", "gitops_webhook_receipts", ["created_at"])
    op.create_table(
        "gitops_controllers",
        *scoped(),
        sa.Column("cluster_id", sa.UUID(), sa.ForeignKey("clusters.id", ondelete="CASCADE"), nullable=False),
        sa.Column("engine", sa.String(16), nullable=False),
        sa.Column("namespace", sa.String(63), nullable=False),
        sa.Column("name", sa.String(253), nullable=False),
        sa.Column("uid", sa.String(128), nullable=False),
        sa.Column("target_namespace", sa.String(63), nullable=False),
        sa.UniqueConstraint("cluster_id", "target_namespace"),
    )
    for table in ("gitops_webhooks", "gitops_controllers"):
        for column in ("organization_id", "project_id"):
            op.create_index(f"ix_{table}_{column}", table, [column])
    op.create_index("ix_gitops_controllers_cluster_id", "gitops_controllers", ["cluster_id"])


def downgrade():
    op.drop_table("gitops_controllers")
    op.drop_table("gitops_webhook_receipts")
    op.drop_table("gitops_webhooks")
