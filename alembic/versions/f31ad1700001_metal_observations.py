"""SHFE snapshot history, independent of existing main quotes."""

import sqlalchemy as sa

from alembic import op

revision = "f31ad1700001"
down_revision = "e31ad1600001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "metal_observation",
        sa.Column("code", sa.String(4), primary_key=True),
        sa.Column("trade_date", sa.Date(), primary_key=True),
        sa.Column("dataset", sa.String(24), primary_key=True),
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column(
            "observed", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM metal_observation LIMIT 1")):
        raise RuntimeError("Keep nonempty commodity observations on application rollback")
    op.drop_table("metal_observation")
