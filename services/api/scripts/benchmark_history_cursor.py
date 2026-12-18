"""Compare deep render-history continuations on identical rows in a disposable in-memory SQLite DB.

From services/api: .venv/Scripts/python scripts/benchmark_history_cursor.py
The timing covers the SQLAlchemy query and its small JSON projections; it is not HTTP latency.
"""
from __future__ import annotations

import json
import statistics
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import and_, create_engine, event, or_

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.models import Base  # noqa: E402
from app.models import RenderJobRecord as Job
from app.rendering.history import history_statement  # noqa: E402


def main():
    engine = create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        pid, start = "fixture", datetime(2026, 1, 2, tzinfo=UTC)

        def key(i):
            return str(UUID(int=i))

        def stamp(i):
            return start + timedelta(seconds=i // 32)

        with engine.begin() as con:
            con.exec_driver_sql("INSERT INTO projects(id,name,schema_version,document,created_at,updated_at) "
                                "VALUES ('fixture','history','1.0','{}','2026-01-01','2026-01-01')")
            for begin in range(0, 60000, 1000):
                con.execute(Job.__table__.insert(), [
                    {"id": key(i), "project_id": pid, "status": "succeeded", "quality": "preview",
                     "created_at": stamp(i), "updated_at": stamp(i), "request_data": {"renderAttempts": 1},
                     "logs_path": "fixture"}
                    for i in range(begin, begin + 1000)
                ])
            con.exec_driver_sql("ANALYZE")
            when, job = stamp(88), key(88)
            statements = {
                "expanded_or": history_statement("sqlite", pid, 51).where(
                    or_(Job.created_at < when, and_(Job.created_at == when, Job.id < job))),
                "row_range": history_statement("sqlite", pid, 51, (when, job)),
            }
            # Alternate order to limit cache/CPU drift; neither run includes fixture setup.
            runs = {name: [] for name in statements}
            for trial in range(18):
                for name, statement in (statements.items() if trial % 2 else reversed(statements.items())):
                    t = time.perf_counter()
                    ids = [row.id for row in con.execute(statement)]
                    latency = (time.perf_counter() - t) * 1000
                    assert ids == [key(i) for i in range(87, 36, -1)]
                    if trial >= 2:
                        runs[name].append(latency)
            for name, statement in statements.items():
                captured = []

                def capture(_con, _cursor, sql, params, _ctx, _many, output=captured):
                    output.append((sql, params))

                event.listen(con, "before_cursor_execute", capture)
                try:
                    con.execute(statement).all()
                finally:
                    event.remove(con, "before_cursor_execute", capture)
                (sql, params), = captured
                plan = [row[3] for row in con.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params)]
                print(json.dumps({"predicate": name, "jobs": 60000, "rows": 51,
                                  "median_query_ms": round(statistics.median(runs[name]), 3), "plan": plan}))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
