"""Provider-connection names are unique per project, not per organization.

Each project has its own built-in "Linux servers (SSH)" connection, because API reads only see
the active project's rows. Rows without a project (the organization level) stay one group, so
NULL project IDs compare equal (PostgreSQL 15+ NULLS NOT DISTINCT).
"""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("uq_provider_connections_organization_id_name", "provider_connections", type_="unique")
    op.create_unique_constraint(
        "uq_provider_connections_organization_id_project_id_name",
        "provider_connections",
        ["organization_id", "project_id", "name"],
        postgresql_nulls_not_distinct=True,
    )


def downgrade():
    # Fails if two projects already use the same connection name; rename one first.
    op.drop_constraint(
        "uq_provider_connections_organization_id_project_id_name", "provider_connections", type_="unique"
    )
    op.create_unique_constraint(
        "uq_provider_connections_organization_id_name", "provider_connections", ["organization_id", "name"]
    )
