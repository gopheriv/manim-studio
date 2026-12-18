"""Backfill project summary counters and index reads, active recovery and paged history.

Revision ID: 20261218_0009
Revises: 20261217_0008

Run with old writers stopped before rolling out the corresponding app version. The new
writer maintains both counters transactionally. This migration never rewrites project
documents or rebuilds a parent table that has dependent render/revision records.
"""
import sqlalchemy as sa
from alembic import context, op

from app.project_storage_schema import (
    BACKFILL_POSTGRES,
    BACKFILL_SQLITE,
    COLUMNS_V9,
    HISTORY_INDEX,
    HISTORY_PRE_V9,
    HISTORY_V9,
    INDEXES_V9,
    ensure_sqlite_projections,
)

revision = "20261218_0009"
down_revision = "20261217_0008"
branch_labels = None
depends_on = None


def _sqlite_transaction():
    # sqlite3 legacy mode otherwise autocommits leading ALTER TABLE statements. Roll
    # them back along with the backfill if validation, overflow, or a later step fails.
    connection = op.get_bind()
    if not connection.connection.dbapi_connection.in_transaction:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    return connection


def upgrade() -> None:
    dialect = op.get_context().dialect.name
    if dialect == "sqlite" and not context.is_offline_mode():
        # Some old local DBs have already been automatically bootstrapped by the app.
        ensure_sqlite_projections(_sqlite_transaction(), authoritative_backfill=True)
        return
    if dialect not in {"postgresql", "sqlite"}:
        raise NotImplementedError("The project projections migration supports SQLite and PostgreSQL")
    for name, ddl in COLUMNS_V9.items():
        op.execute(f"ALTER TABLE projects ADD COLUMN {name} {ddl}")
    op.execute(sa.text(BACKFILL_POSTGRES if dialect == "postgresql" else BACKFILL_SQLITE))
    for name, definition in INDEXES_V9.items():
        op.execute(f"CREATE INDEX {name} {definition}")
    op.drop_index(HISTORY_INDEX, table_name="render_jobs")
    op.execute(HISTORY_V9)


def downgrade() -> None:
    if op.get_context().dialect.name == "sqlite" and not context.is_offline_mode():
        _sqlite_transaction()
    op.drop_index(HISTORY_INDEX, table_name="render_jobs")
    op.execute(HISTORY_PRE_V9)
    for name, definition in reversed(INDEXES_V9.items()):
        op.drop_index(name, table_name="projects" if definition.startswith("ON projects(") else "render_jobs")
    # Native SQLite DROP COLUMN (3.35+), so dependent render/revision rows are not cascaded.
    op.drop_column("projects", "asset_bytes")
    op.drop_column("projects", "scene_count")
