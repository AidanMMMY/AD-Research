"""add user_id to live_trade_config (owner-scope)

Adds an optional ``user_id`` foreign key on ``live_trade_config`` so each
live-trade config can be owner-scoped. Existing configs are intentionally
left at ``user_id = NULL`` — they are treated as "shared legacy" configs
and remain visible to every authenticated user.

Revision ID: 2026_07_05_add_user_id_to_live_trade_config
Revises: 2026_07_04_add_pool_user_id
Create Date: 2025-07-05 00:00:00.000000
"""


import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "2026_07_05_add_user_id_to_live_trade_config"
down_revision: str | None = "2026_07_04_add_pool_user_id"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    """Add ``user_id`` FK + index to ``live_trade_config`` (NULL-safe)."""
    # Alembic creates version_num as VARCHAR(32). This is the first
    # longer revision, and Alembic writes its ID immediately after upgrade().
    # Keep every published ID and widen before that write, never on "current".
    # Downgrades retain the width for subsequent branch/head transitions.
    if op.get_context().dialect.name == "postgresql":
        op.alter_column("alembic_version", "version_num", type_=sa.Text())

    op.add_column(
        "live_trade_config",
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            comment="Owner user id (NULL = shared legacy config)",
        ),
    )
    op.create_index(
        "ix_live_trade_config_user_id",
        "live_trade_config",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the ``user_id`` FK + index from ``live_trade_config``."""
    op.drop_index("ix_live_trade_config_user_id", table_name="live_trade_config")
    op.drop_column("live_trade_config", "user_id")
