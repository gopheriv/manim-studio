"""Frozen v0009 DDL shared by Alembic and existing unversioned SQLite workspaces.

Keep these definitions stable: later schema changes need their own revision. Backfill stays
inside the database, so even large scene graphs never cross the Python process boundary.
"""
from sqlalchemy import Connection, inspect

# The OR form is intentional: SQLite can use this partial index for status = ? with a
# bound queued/running value, but cannot prove that predicate implies status IN (...).
ACTIVE_V9 = "status = 'queued' OR status = 'running'"
INDEXES_V9 = {
    "ix_projects_owner_updated": "ON projects(owner_id, updated_at, id)",
    "ix_render_jobs_owner_status": "ON render_jobs(owner_id, status)",
    "ix_render_jobs_active_recovery": f"ON render_jobs(status, updated_at, id) WHERE {ACTIVE_V9}",
}
HISTORY_INDEX = "ix_render_jobs_project_created"
HISTORY_V9 = f"CREATE INDEX {HISTORY_INDEX} ON render_jobs(project_id, created_at, id)"
HISTORY_PRE_V9 = f"CREATE INDEX {HISTORY_INDEX} ON render_jobs(project_id, created_at)"

# SQLite has dynamic typing even for a BIGINT column. The cast equality also rejects
# stray text/fractional writes, while PostgreSQL already enforces the native types.
SCENE_COUNT_CHECK_V9 = "scene_count BETWEEN 1 AND 2147483647 AND scene_count = CAST(scene_count AS INTEGER)"
ASSET_BYTES_CHECK_V9 = "asset_bytes >= 0 AND asset_bytes = CAST(asset_bytes AS BIGINT)"
COLUMNS_V9 = {
    "scene_count": f"INTEGER NOT NULL DEFAULT 1 CONSTRAINT ck_projects_scene_count CHECK ({SCENE_COUNT_CHECK_V9})",
    "asset_bytes": f"BIGINT NOT NULL DEFAULT 0 CONSTRAINT ck_projects_asset_bytes CHECK ({ASSET_BYTES_CHECK_V9})",
}

# Missing/NULL sizes count zero, including pre-alias documents using size_bytes.
# A malformed/negative/overflowing size must fail the NOT NULL update (or the integer
# conversion), rather than silently undercharging an account. The original JSON is untouched.
BACKFILL_SQLITE = """
UPDATE projects SET
    scene_count = CASE WHEN json_type(document) = 'object'
        AND coalesce(json_type(document, '$.scenes'), 'null') IN ('array','null')
        THEN max(1, coalesce(json_array_length(document, '$.scenes'), 0)) END,
    asset_bytes = CASE WHEN coalesce(json_type(document, '$.assets'), 'null') IN ('array','null')
        THEN (SELECT CASE WHEN count(*) = count(CASE WHEN
                entry_type = 'object' AND (size_type IS NULL OR size_type = 'null' OR
                (size_type = 'integer' AND typeof(n) = 'integer' AND n >= 0)) THEN 1 END)
              THEN coalesce(sum(n), 0) END
              FROM (
                  SELECT a.type AS entry_type,
                    CASE WHEN json_type(a.value, '$.sizeBytes') IS NULL THEN json_type(a.value, '$.size_bytes')
                         ELSE json_type(a.value, '$.sizeBytes') END AS size_type,
                    CASE WHEN json_type(a.value, '$.sizeBytes') IS NULL THEN json_extract(a.value, '$.size_bytes')
                         ELSE json_extract(a.value, '$.sizeBytes') END AS n
                  FROM json_each(coalesce(json_extract(projects.document, '$.assets'), '[]')) AS a
              )) END
"""
BACKFILL_POSTGRES = """
UPDATE projects SET
    scene_count = CASE WHEN json_typeof(document) = 'object' THEN
        CASE WHEN coalesce(json_typeof(document->'scenes'), 'null') = 'null' THEN 1
             ELSE greatest(1, json_array_length(document->'scenes')) END END,
    asset_bytes = (SELECT CASE WHEN count(*) = count(CASE WHEN
            json_typeof(item) = 'object' AND
            (size IS NULL OR json_typeof(size) = 'null' OR
            (json_typeof(size) = 'number' AND size::text ~ '^[0-9]+$')) THEN 1 END)
        THEN coalesce(sum(CASE WHEN size IS NULL OR json_typeof(size) = 'null' THEN 0
                               ELSE size::text::bigint END), 0) END
        FROM json_array_elements(CASE WHEN coalesce(json_typeof(document->'assets'), 'null') = 'null'
                                      THEN '[]'::json ELSE document->'assets' END) a(item)
        CROSS JOIN LATERAL (VALUES (coalesce(item->'sizeBytes', item->'size_bytes'))) v(size))
"""


def ensure_sqlite_projections(connection: Connection, *, authoritative_backfill: bool = False) -> None:
    """Caller holds BEGIN IMMEDIATE (or a migration write transaction), including for DDL."""
    cols = {c["name"] for c in inspect(connection).get_columns("projects")}
    changed = False
    for name, ddl in COLUMNS_V9.items():
        if name not in cols:
            connection.exec_driver_sql(f"ALTER TABLE projects ADD COLUMN {name} {ddl}")
            changed = True
    if changed or authoritative_backfill:
        connection.exec_driver_sql(BACKFILL_SQLITE)
    for name, definition in INDEXES_V9.items():
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {name} {definition}")
    history = next((i for i in inspect(connection).get_indexes("render_jobs") if i["name"] == HISTORY_INDEX), None)
    if history is None or history["column_names"] != ["project_id", "created_at", "id"]:
        connection.exec_driver_sql(f"DROP INDEX IF EXISTS {HISTORY_INDEX}")
        connection.exec_driver_sql(HISTORY_V9)
