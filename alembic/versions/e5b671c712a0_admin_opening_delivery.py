"""Track delivery and lifetime of administrator-issued invitations.

All fields are nullable. Existing credentials, flags and emails are left alone.
"""

import sqlalchemy as sa

from alembic import op

revision = "e5b671c712a0"
down_revision = "d4acb92018a1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("opening_status", sa.String(16), nullable=True))
    op.add_column("users", sa.Column("opening_version", sa.Integer(), nullable=True))
    op.add_column(
        "users", sa.Column("opening_attempted_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "users", sa.Column("opening_expires_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade():
    # An older server has no expiry guard. Don't resurrect unredeemed invites.
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM users WHERE opening_status IS NOT NULL AND opening_status <> 'completed' LIMIT 1"
            )
        )
        .first()
    ):
        raise RuntimeError("Resolve pending invitations before removing expiry enforcement")
    for name in ("opening_expires_at", "opening_attempted_at", "opening_version", "opening_status"):
        op.drop_column("users", name)
