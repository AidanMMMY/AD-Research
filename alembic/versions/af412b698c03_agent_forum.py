"""Create private Agent discussions without touching research snapshots."""

import sqlalchemy as sa

from alembic import op

revision = "af412b698c03"
down_revision = "762ecba09c11"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agent_forum_topic",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("owner", sa.Integer(), nullable=False),
        sa.Column("source", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("shared", sa.Boolean(), nullable=False, index=True),
        sa.Column("active", sa.Integer(), unique=True),
        sa.Column("updated", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "agent_forum_entry",
        sa.Column("topic", sa.String(32), sa.ForeignKey("agent_forum_topic.id"), primary_key=True),
        sa.Column("seq", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("day", sa.Date()),
        sa.Column("slot", sa.Integer()),
        sa.UniqueConstraint("day", "slot", name="uq_forum_budget"),
    )


def downgrade():
    op.drop_table("agent_forum_entry")
    op.drop_table("agent_forum_topic")
