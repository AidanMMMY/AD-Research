"""Freeze weekly stock research snapshots separately from user research."""

import sqlalchemy as sa

from alembic import op

revision = "d28ed1700001"
down_revision = "de28aa018027"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "discovery_edition",
        sa.Column("market", sa.String(8), primary_key=True),
        sa.Column("week", sa.Date(), primary_key=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM discovery_edition LIMIT 1")).first():
        raise RuntimeError("Archive frozen editions before dropping the table")
    op.drop_table("discovery_edition")
