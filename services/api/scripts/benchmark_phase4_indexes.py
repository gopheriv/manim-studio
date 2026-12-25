"""Inspect project, quota and recovery index plans on disposable in-memory SQLite only.

Run from services/api with the project interpreter. Work is SQLite VM instructions, not time
and not pages read. Both sides use identical seeded rows, SQL and parameters; only the
Phase 4 access-path indexes change. Planner and instruction counts vary by SQLite version.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.models import Base  # noqa: E402
from app.project_storage_schema import INDEXES_V9  # noqa: E402


def main() -> None:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    raw = engine.raw_connection()
    db = raw.driver_connection

    def stamp(i):
        return f"2026-01-01 {i // 3600 % 24:02}:{i // 60 % 60:02}:{i % 60:02}"

    try:
        db.executemany("""INSERT INTO projects (id,owner_id,name,schema_version,document,created_at,updated_at)
            VALUES (?,?,?,'1.0.0','{}','2026-01-01',?)""",
                       [(str(i), str(i % 32), f"project {i}", stamp(i)) for i in range(3200)])
        db.executemany("""INSERT INTO render_jobs
            (id,owner_id,project_id,status,quality,created_at,updated_at,request_data,cancel_requested,logs_path)
            VALUES (?,?,?,?,'low',?,?,'{}',0,'log')""",
                       [(str(i), str(i % 32), str(i % 3200), "queued" if i % 101 == 0 else "running" if i % 211 == 0
                         else "succeeded", stamp(i), stamp(i)) for i in range(12000)])
        queries = {
            "listing": ("SELECT id,name,updated_at FROM projects WHERE owner_id=? ORDER BY updated_at DESC", ("5",)),
            "quota": ("SELECT count(*) FROM render_jobs WHERE owner_id=? AND status=?", ("5", "queued")),
            "queued": ("SELECT id FROM render_jobs WHERE status=? AND cancel_requested IS 0 AND task_id IS NULL "
                       "ORDER BY updated_at,id LIMIT 1", ("queued",)),
            "running": ("SELECT id FROM render_jobs WHERE status=? AND cancel_requested IS 0 AND task_id IS NULL "
                        "ORDER BY updated_at,id", ("running",)),
        }
        for name in INDEXES_V9:
            db.execute(f"DROP INDEX {name}")
        results = {"sqlite": sqlite3.sqlite_version}
        for phase in ("before", "after"):
            if phase == "after":
                for name, ddl in INDEXES_V9.items():
                    db.execute(f"CREATE INDEX {name} {ddl}")
            db.execute("ANALYZE")
            measured = {}
            for name, (sql, params) in queries.items():
                plan = [r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, params)]
                instructions = [0]

                def progress(counter=instructions):
                    counter[0] += 1
                    return 0

                db.set_progress_handler(progress, 1)
                count = len(db.execute(sql, params).fetchall())
                db.set_progress_handler(None, 0)
                measured[name] = {"rows": count, "instructions": instructions[0], "plan": plan}
            results[phase] = measured
        print(json.dumps(results, indent=2))
    finally:
        raw.close()
        engine.dispose()


if __name__ == "__main__":
    main()
