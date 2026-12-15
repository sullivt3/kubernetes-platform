"""Record when the provider last reported a machine's power state.

Power state comes from the provider (at provisioning, while waiting for an address, and after a
power action). The UI shows it as its own fact, so it needs its own observation time. Existing
rows stay NULL ("not reported yet") rather than inventing a time.
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("machines", sa.Column("power_observed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("machines", "power_observed_at")
