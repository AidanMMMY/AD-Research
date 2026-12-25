"""Aggregate-friendly interaction samples and non-sliding login deadlines."""

import sqlalchemy as sa

from alembic import op

revision = "2c92e9ed0731"
down_revision = "f613cb2ac781"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("refresh_tokens", sa.Column("last_interaction_at", sa.DateTime(timezone=True)))
    op.create_table(
        "user_activity",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event", sa.String(32), nullable=False),
        sa.Column("area", sa.String(32), nullable=False),
        sa.Column("bucket", sa.Integer()),
        sa.UniqueConstraint("user_id", "event", "bucket", name="uq_activity_sample"),
    )
    op.create_index("ix_activity_actor_time", "user_activity", ["user_id", "at"])
    op.create_index("ix_activity_time", "user_activity", ["at"])


def downgrade():
    op.drop_table("user_activity")
    op.drop_column("refresh_tokens", "last_interaction_at")
