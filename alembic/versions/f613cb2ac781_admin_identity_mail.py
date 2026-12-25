"""Bind the sample mailbox owner once and cascade watchlist ownership on rename."""

import sqlalchemy as sa

from alembic import op

revision = "f613cb2ac781"
down_revision = "e5b671c712a0"
branch_labels = None
depends_on = None


def _favorites(onupdate):
    for fk in sa.inspect(op.get_bind()).get_foreign_keys("user_favorite"):
        if fk["constrained_columns"] == ["username"] and fk["referred_table"] == "users":
            op.drop_constraint(fk["name"], "user_favorite", type_="foreignkey")
    op.create_foreign_key(
        "fk_user_favorite_owner",
        "user_favorite",
        "users",
        ["username"],
        ["username"],
        ondelete="CASCADE",
        onupdate=onupdate,
    )


def upgrade():
    op.add_column("users", sa.Column("nickname", sa.String(32), nullable=True))
    op.add_column(
        "users", sa.Column("mail_tester", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "users", sa.Column("reset_notice", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    # Pin the existing account. Never resolve by mutable login name at delivery.
    op.execute(
        """
        UPDATE users SET mail_tester = true
         WHERE lower(username) = 'aidan'
           AND (SELECT count(*) FROM users WHERE lower(username) = 'aidan') = 1
    """
    )
    op.create_index(
        "uq_users_mail_tester",
        "users",
        ["mail_tester"],
        unique=True,
        postgresql_where=sa.text("mail_tester"),
    )
    _favorites("CASCADE")


def downgrade():
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM users WHERE reset_notice AND opening_status <> 'completed' LIMIT 1"
            )
        )
        .first()
    ):
        raise RuntimeError("Resolve pending reset notices before downgrade")
    _favorites(None)
    op.drop_index("uq_users_mail_tester", table_name="users")
    op.drop_column("users", "nickname")
    op.drop_column("users", "reset_notice")
    op.drop_column("users", "mail_tester")
