"""Keep selected filing excerpts with the original decision and each review."""

import sqlalchemy as sa

from alembic import op

revision = "d4acb92018a1"
down_revision = "c6a231ea2d55"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("research_cases", sa.Column("target", sa.JSON(), nullable=True))
    op.add_column("research_reviews", sa.Column("citation", sa.JSON(), nullable=True))
    op.add_column("research_reviews", sa.Column("outcome", sa.String(16), nullable=True))


def downgrade():
    op.drop_column("research_reviews", "outcome")
    op.drop_column("research_reviews", "citation")
    op.drop_column("research_cases", "target")
