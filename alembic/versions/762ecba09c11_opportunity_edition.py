"""Keep the periodic research archive separate from daily reports."""

import sqlalchemy as sa

from alembic import op

revision = "762ecba09c11"
down_revision = "2c92e9ed0731"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "opportunity_edition",
        sa.Column("period", sa.String(8), primary_key=True),
        sa.Column("cutoff", sa.Date(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("payload", sa.JSON(), nullable=False),
    )

    op.create_table(
        "report_delivery",
        sa.Column("period", sa.String(8), primary_key=True),
        sa.Column("cutoff", sa.Date(), primary_key=True),
        sa.Column("address_hash", sa.String(64), primary_key=True),
        sa.Column("uid", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )


def downgrade():
    op.drop_table("report_delivery")
    op.drop_table("opportunity_edition")
