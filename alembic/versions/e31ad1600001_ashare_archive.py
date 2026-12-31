"""Private A-share history receipts and source-specific daily valuation fields."""

import sqlalchemy as sa

from alembic import op

revision = "e31ad1600001"
down_revision = "d29ed0900001"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("SET LOCAL lock_timeout = '2s'")
    op.add_column("stock_fundamental", sa.Column("pe", sa.Numeric(14, 4)))
    op.add_column("stock_fundamental", sa.Column("turnover_rate", sa.Numeric(14, 4)))
    op.create_table(
        "ashare_archive_batch",
        sa.Column("batch", sa.String(48), primary_key=True),
        sa.Column("code", sa.String(20), nullable=False),
        sa.Column("listed", sa.Date),
        sa.Column("start", sa.Date),
        sa.Column("end", sa.Date),
        sa.Column("priority", sa.Integer, nullable=False),
        sa.Column("state", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("available", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started", sa.DateTime(timezone=True)),
        sa.Column("received", sa.DateTime(timezone=True)),
        sa.Column("finished", sa.DateTime(timezone=True)),
        sa.Column("sha256", sa.String(64)),
        sa.Column("snapshot", sa.LargeBinary),
        sa.Column("receipt", sa.JSON),
    )
    op.create_index("ix_ashare_queue", "ashare_archive_batch", ["state", "priority", "batch"])


def downgrade():
    # Never remove receipts or attributed values as a side effect of code rollback.
    bind = op.get_bind()
    if (
        bind.execute(sa.text("SELECT 1 FROM ashare_archive_batch LIMIT 1")).first()
        or bind.execute(
            sa.text(
                "SELECT 1 FROM stock_fundamental WHERE pe IS NOT NULL OR turnover_rate IS NOT NULL LIMIT 1"
            )
        ).first()
    ):
        raise RuntimeError("Archive is populated; pause its queue and roll back code only.")
    op.drop_table("ashare_archive_batch")
    op.drop_column("stock_fundamental", "turnover_rate")
    op.drop_column("stock_fundamental", "pe")
