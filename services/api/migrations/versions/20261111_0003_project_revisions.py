"""Record approved scene proposals and their resulting snapshots."""
from alembic import op
import sqlalchemy as sa


revision = "20261111_0003"
down_revision = "20261110_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scene_id", sa.String(36), nullable=False),
        sa.Column("parent_id", sa.String(36)),
        sa.Column("base_revision", sa.String(64), nullable=False),
        sa.Column("ir_digest", sa.String(64), nullable=False),
        sa.Column("patch", sa.JSON(), nullable=False),
        sa.Column("scene_document", sa.JSON(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_project_revisions_scene_time", "project_revisions", ["project_id", "scene_id", "applied_at"])


def downgrade() -> None:
    op.drop_index("ix_project_revisions_scene_time", table_name="project_revisions")
    op.drop_table("project_revisions")
