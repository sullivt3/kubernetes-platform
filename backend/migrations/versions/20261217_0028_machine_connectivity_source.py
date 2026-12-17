"""Record which check produced a machine's connectivity result.

- connectivity_source: monitor (the periodic background probe) or operation (an operation that
  connected, such as an inspection); NULL for results recorded before this revision.
- connectivity_operation_id: the operation, when the source is an operation.
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("machines", sa.Column("connectivity_source", sa.String(16), nullable=True))
    op.add_column("machines", sa.Column("connectivity_operation_id", postgresql.UUID(as_uuid=True), nullable=True))


def downgrade():
    op.drop_column("machines", "connectivity_operation_id")
    op.drop_column("machines", "connectivity_source")
