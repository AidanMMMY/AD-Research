"""Add private research cases, immutable reviews and opt-in exchanges."""

import sqlalchemy as sa

from alembic import op

revision = "c6a231ea2d55"
down_revision = "ace37e584fa0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_cases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("symbol", sa.String(20), nullable=False),
        sa.Column("thesis", sa.Text(), nullable=False),
        sa.Column("contrary", sa.Text(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
        sa.Column("report_cursor", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.create_index("ix_cases_owner_due", "research_cases", ["owner_id", "due_on"])
    op.create_table(
        "research_reviews",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "case_id",
            sa.Integer(),
            sa.ForeignKey("research_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("verdict", sa.String(16), nullable=False),
        sa.Column("evidence", sa.Text(), nullable=False),
        sa.Column("original_due", sa.Date(), nullable=False),
        sa.Column("report_id", sa.Integer()),
        sa.Column("report_title", sa.String(512)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_research_reviews_case_id", "research_reviews", ["case_id"])
    op.create_table(
        "research_exchanges",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "case_id",
            sa.Integer(),
            sa.ForeignKey("research_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "recipient_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("answer", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("case_id", "recipient_id", name="uq_case_recipient"),
    )
    op.create_index("ix_research_exchanges_recipient_id", "research_exchanges", ["recipient_id"])
    op.create_table(
        "desk_preferences",
        sa.Column(
            "user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("email_enabled", sa.Boolean(), nullable=False),
        sa.Column("verified_address", sa.String(255)),
        sa.Column("verification_hash", sa.String(64)),
        sa.Column("verification_expires", sa.DateTime(timezone=True)),
        sa.Column("remaining_attempts", sa.Integer()),
        sa.Column("last_attempt", sa.Date()),
        sa.Column("last_success", sa.Date()),
    )


def downgrade():
    for name in ("desk_preferences", "research_exchanges", "research_reviews", "research_cases"):
        op.drop_table(name)
