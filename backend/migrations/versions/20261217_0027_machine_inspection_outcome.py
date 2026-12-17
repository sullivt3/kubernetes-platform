"""Record each machine inspection's outcome, separately from the facts it last produced.

- inspection_status: succeeded, partial (some facts could not be read) or failed (nothing
  read). Existing inspected machines are marked succeeded with their inspection time; machines
  never inspected stay NULL.
- inspection_attempted_at / inspection_error: the latest attempt, which may be newer than
  inspected_at (the time of the facts) when it failed.
- inspection_changes: what differed from the previous inspection (facts and check results).
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("machines", sa.Column("inspection_status", sa.String(16), nullable=True))
    op.add_column("machines", sa.Column("inspection_attempted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("machines", sa.Column("inspection_error", sa.Text(), nullable=True))
    op.add_column(
        "machines",
        sa.Column("inspection_changes", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.execute(
        "UPDATE machines SET inspection_status = 'succeeded', inspection_attempted_at = inspected_at "
        "WHERE inspected_at IS NOT NULL"
    )


def downgrade():
    for name in ("inspection_changes", "inspection_error", "inspection_attempted_at", "inspection_status"):
        op.drop_column("machines", name)
