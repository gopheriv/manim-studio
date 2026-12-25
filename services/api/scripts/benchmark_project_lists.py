"""Measure list and quota paths on 24 disposable four-scene parabola projects."""

import json
import os
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def run():
    from fastapi.testclient import TestClient
    from sqlalchemy import event, select

    from app import account_quotas, storage
    from app.db import dispose_engines, engine_for_url, session_scope
    from app.main import app
    from app.models import ProjectRecord, RenderJobRecord
    from app.schemas import ProjectDocument

    fixture = json.loads((ROOT.parent.parent / "examples/algebra_parabola.json").read_text(encoding="utf-8"))
    stamp = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(24):

        def uid(label, index=i):
            return str(uuid5(NAMESPACE_URL, f"studio-bench/{index}/{label}"))

        scenes = [
            dict(id=uid(f"s{j}"), name=f"Scene {j}", graph=fixture["graph"], timeline=fixture["timeline"], createdAt=stamp, updatedAt=stamp)
            for j in range(4)
        ]
        project = ProjectDocument.model_validate(
            dict(
                fixture,
                id=uid("p"),
                name=f"Lesson {i}",
                scenes=scenes,
                activeSceneId=scenes[0]["id"],
                updatedAt=stamp + timedelta(seconds=i),
                createdAt=stamp,
                assets=[dict(id=uid("a"), name="audio.wav", mediaType="audio/wav", location="fixture/audio", sizeBytes=12000 + i)],
            )
        )
        storage.save_project(project)
    client = TestClient(app)
    sql = []

    def capture(conn, cursor, stmt, params, context, many):
        if stmt.lstrip().lower().startswith("select"):
            sql.append(stmt)

    event.listen(engine_for_url(), "before_cursor_execute", capture)

    def legacy_quota(session):
        # Same projected-document/Python scans as the pre-Phase-4 implementation.
        projects = session.scalars(select(ProjectRecord.document).where(ProjectRecord.owner_id.is_(None)))
        assets = sum(asset["sizeBytes"] for project in projects for asset in project["assets"])
        sizes = session.scalars(select(account_quotas.RENDER_ARTIFACT_BYTES).where(
            RenderJobRecord.owner_id.is_(None), RenderJobRecord.artifact_path.is_not(None),
        ))
        return assets, sum(size or 0 for size in sizes)

    def probe(*, summary):
        sql.clear()
        start = perf_counter()
        response = client.get("/api/projects?summary=true" if summary else "/api/projects")
        response.raise_for_status()
        docs = response.json()
        elapsed = (perf_counter() - start) * 1000
        list_sql = list(sql)
        open_bytes = len(response.content)
        if summary:
            # First boot without a local draft makes a second request for exactly one document.
            detail = client.get("/api/projects/" + docs[0]["id"])
            detail.raise_for_status()
            opened = detail.json()
            assert opened["graph"] and opened["id"] == docs[0]["id"]
            open_bytes += len(detail.content)
        open_ms = (perf_counter() - start) * 1000
        assert [d["name"] for d in docs] == [f"Lesson {i}" for i in reversed(range(24))]
        if summary:
            assert all(d["sceneCount"] == 4 for d in docs)
        sql.clear()
        start = perf_counter()
        with session_scope() as session:
            assets, renders = account_quotas.storage_usage(session, None) if summary else legacy_quota(session)
        spent = (perf_counter() - start) * 1000
        assert (assets, renders) == (sum(12000 + i for i in range(24)), 0)
        return (
            elapsed,
            spent,
            len(response.content),
            open_ms,
            open_bytes,
            len(list_sql),
            len(sql),
            int(any("projects.document" in s for s in list_sql)),
            int(any("projects.document" in s for s in sql)),
        )

    probe(summary=False)
    probe(summary=True)
    runs = {False: [], True: []}
    for i in range(9):
        for summary in ((False, True) if i % 2 == 0 else (True, False)):
            runs[summary].append(probe(summary=summary))
    keys = ("list_http_ms", "quota_ms", "response_bytes", "open_http_ms", "open_response_bytes",
            "list_selects", "quota_selects",
            "list_reads_document", "quota_reads_document")
    results = {("summary" if mode else "legacy"): dict(zip(keys, map(median, zip(*samples))))
               for mode, samples in runs.items()}
    print(json.dumps(results), flush=True)
    client.close()
    dispose_engines()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="studio-p4-project-bench-") as tmp:
        os.environ.update(
            MANIM_STUDIO_DATA_DIR=tmp,
            DATABASE_URL="sqlite+pysqlite:///" + (Path(tmp) / "bench.db").as_posix(),
            MANIM_STUDIO_ACCESS_MODE="local",
            MANIM_STUDIO_API_TOKEN="",
            MANIM_STUDIO_DATABASE_AUTO_CREATE="true",
        )
        run()
