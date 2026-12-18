"""Record what the last check against its provider found for a machine.

- provider_checked_at: when the platform last compared the machine with its provider (the
  background check for Local Docker, or a "Check machines" operation); NULL before the first.
- provider_problems: what needs attention, as [{code, message}]; an empty list when the check
  found nothing; NULL before the first check.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("machines", sa.Column("provider_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("machines", sa.Column("provider_problems", postgresql.JSONB(), nullable=True))


def downgrade():
    op.drop_column("machines", "provider_problems")
    op.drop_column("machines", "provider_checked_at")
