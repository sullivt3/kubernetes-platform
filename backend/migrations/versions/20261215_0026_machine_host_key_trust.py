"""Record how and when a machine's SSH host key was trusted, and a changed key's fingerprint.

- host_key_trust / host_key_trusted_at: first use, verified against a fingerprint given at
  registration, or explicitly re-trusted. Existing pinned keys were trusted on first use; their
  time is unknown and stays NULL rather than being invented.
- host_key_expected_fingerprint: the registration-time fingerprint the first contact must match.
- host_key_presented_fingerprint / _at: the last different key a server presented, so the UI
  can show it and re-trust can name exactly that key.
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

COLUMNS = (
    ("host_key_trust", sa.String(16)),
    ("host_key_trusted_at", sa.DateTime(timezone=True)),
    ("host_key_expected_fingerprint", sa.String(128)),
    ("host_key_presented_fingerprint", sa.String(128)),
    ("host_key_presented_at", sa.DateTime(timezone=True)),
)


def upgrade():
    for name, type_ in COLUMNS:
        op.add_column("machines", sa.Column(name, type_, nullable=True))
    op.execute("UPDATE machines SET host_key_trust = 'first_use' WHERE host_key_fingerprint IS NOT NULL")


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column("machines", name)
