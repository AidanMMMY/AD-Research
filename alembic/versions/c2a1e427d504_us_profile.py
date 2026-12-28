"""Nullable evidence for pilot US equity observations. No historical rewrite."""

import sqlalchemy as sa

from alembic import op

revision = "c2a1e427d504"
down_revision = "bb83fb273ac9"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("etf_info", sa.Column("us_profile", sa.JSON(), nullable=True))


def downgrade():
    # Never strip provenance from live observations.
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM etf_info WHERE us_profile IS NOT NULL LIMIT 1"))
        .first()
    ):
        raise RuntimeError("Archive and reconcile US profile snapshots before downgrade")
    op.drop_column("etf_info", "us_profile")
