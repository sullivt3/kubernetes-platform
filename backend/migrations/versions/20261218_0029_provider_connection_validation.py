"""Record why a provider connection's validation failed and what it reached.

- status_code: why the last validation failed (auth_failed, tls_failed, unreachable, rejected,
  identity_changed, failed); NULL when it succeeded or has not run.
- validated_identity: what the last successful validation reached (an AWS account, a GCP
  project, a Docker engine), compared on every later validation while the connection owns
  machines; NULL until a validation succeeds.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("provider_connections", sa.Column("status_code", sa.String(32), nullable=True))
    op.add_column("provider_connections", sa.Column("validated_identity", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("provider_connections", "validated_identity")
    op.drop_column("provider_connections", "status_code")
