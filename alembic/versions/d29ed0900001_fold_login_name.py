"""Keep display names intact and enforce a single case-insensitive login name."""

import sqlalchemy as sa

from alembic import op

revision = "d29ed0900001"
down_revision = "d28ed1800001"
branch_labels = None
depends_on = None


_COLLISION = """
    SELECT 1 FROM (
        SELECT id, lower(trim(username)) AS identity_key FROM users
        UNION ALL
        SELECT id, lower(trim(email)) FROM users WHERE trim(email) <> ''
    ) AS identifiers
    GROUP BY identity_key HAVING count(DISTINCT id) > 1 LIMIT 1
"""


def upgrade():
    if op.get_context().dialect.name == "postgresql":
        # Some historical migrations commit explicitly. Keep the check, lock and
        # index in one atomic statement even on a full replay of the chain.
        op.execute(
            f"""
            DO $fold$
            BEGIN
                SET LOCAL lock_timeout = '5s';
                LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE;
                IF EXISTS ({_COLLISION}) THEN
                    RAISE EXCEPTION 'Ambiguous login identifiers. No accounts have been changed.';
                END IF;
                CREATE UNIQUE INDEX uq_users_username_folded ON users (lower(trim(username)));
            END
            $fold$;
            """
        )
        return
    if not op.get_context().as_sql and op.get_bind().scalar(sa.text(_COLLISION)):
        raise RuntimeError("Ambiguous login identifiers. No accounts have been changed.")
    op.create_index(
        "uq_users_username_folded", "users", [sa.text("lower(trim(username))")], unique=True
    )


def downgrade():
    op.drop_index("uq_users_username_folded", table_name="users")
