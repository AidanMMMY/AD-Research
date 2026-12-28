"""Only explicitly opted-in paper accounts run on the schedule."""

import sqlalchemy as sa

from alembic import op

revision = "de28aa018027"
down_revision = "c2a1e427d504"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_trade_account", sa.Column("scheduled_since", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("paper_trade_account", "scheduled_since")
