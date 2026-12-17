"""Add production query and retention indexes for proposal_runs, render slots, and account tokens.

Revision ID: 20261217_0008
Revises: 20261205_0007
Create Date: 2026-12-17
"""
from alembic import op

revision = "20261217_0008"
down_revision = "20261205_0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_proposal_runs_status_expires", "proposal_runs", ["status", "expires_at"], unique=False)
    op.create_index("ix_proposal_runs_updated_at", "proposal_runs", ["updated_at"], unique=False)
    op.create_index("ix_account_render_slots_expires_at", "account_render_slots", ["expires_at"], unique=False)
    op.create_index("ix_account_tokens_expires_at", "account_tokens", ["expires_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_account_tokens_expires_at", table_name="account_tokens")
    op.drop_index("ix_account_render_slots_expires_at", table_name="account_render_slots")
    op.drop_index("ix_proposal_runs_updated_at", table_name="proposal_runs")
    op.drop_index("ix_proposal_runs_status_expires", table_name="proposal_runs")
