"""Private, opt-in analyst report copies. No backfill."""

import sqlalchemy as sa

from alembic import op

revision = "d28ed1800001"
down_revision = "d28ed1700001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_report_copies",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "owner_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
        ),
        sa.Column(
            "report_id",
            sa.Integer(),
            sa.ForeignKey("research_reports.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("source_ref", sa.String(128), nullable=False),
        sa.Column("license_ref", sa.String(128), nullable=False),
        sa.Column("version", sa.String(64), nullable=False),
        sa.Column("extractor", sa.String(48), nullable=False),
        sa.Column("file_bytes", sa.LargeBinary(), nullable=False),
        sa.Column("pages", sa.JSON(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=False),
        sa.Column("blank_count", sa.Integer(), nullable=False),
        sa.Column(
            "imported_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "owner_id", "report_id", "sha256", name="uq_report_copy_owner_report_hash"
        ),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM research_report_copies LIMIT 1")):
        raise RuntimeError(
            "Private copies exist. Roll back application code without dropping them."
        )
    op.drop_table("research_report_copies")
