"""Run from services/api on a disposable SQLite database; no real projects, workers, or files are read."""
from __future__ import annotations

import hashlib
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

api_root = Path.cwd().resolve()
sys.path.insert(0, str(api_root))
with tempfile.TemporaryDirectory(prefix="studio-p4-history-bench-") as tmp:
    p = Path(tmp)
    os.environ.update(MANIM_STUDIO_DATA_DIR=tmp, DATABASE_URL="sqlite+pysqlite:///" + (p / "fixture.db").as_posix(),
                      MANIM_STUDIO_ACCESS_MODE="local", MANIM_STUDIO_RENDER_QUEUE="local", MANIM_STUDIO_API_TOKEN="",
                      MANIM_STUDIO_ARTIFACT_STORE="local", MANIM_STUDIO_AUTO_CREATE_SCHEMA="true")
    from fastapi.testclient import TestClient
    from sqlalchemy import event, text

    from app.db import dispose_engines, engine_for_url, session_scope
    from app.main import app
    from app.models import RenderJobRecord
    from app.schemas import ProjectDocument
    from app.storage import save_project

    client = TestClient(app)
    eng = engine_for_url()
    fixture = json.loads((api_root.parent.parent / "examples" / "algebra_parabola.json").read_text(encoding="utf-8"))
    clock = datetime(2026, 1, 2, tzinfo=UTC)
    cuts = (50, 180)
    for n in cuts:
        pid = str(uuid5(NAMESPACE_URL, f"history-{n}"))
        doc = ProjectDocument.model_validate({**fixture, "id": pid})
        save_project(doc)
        with session_scope() as s:
            s.add_all([
                RenderJobRecord(id=str(uuid5(NAMESPACE_URL, f"hist-{n}-{i}")), project_id=pid, status="succeeded",
                                quality="preview", created_at=clock + timedelta(seconds=i),
                                updated_at=clock + timedelta(seconds=i+1), logs_path=str(p / "none.log"),
                                message=f"Render {i}", request_data={
                                    "sceneId": "orbit", "sceneName": "Orbit", "revision": f"rev-{i}",
                                    "renderAttempts": 1, "hasAudio": i % 2 == 0, "hasSubtitles": i % 3 == 0,
                                    "manifest": {"schemaVersion":"m2m.artifact.v1", "visualReport": {
                                        "status":"findings", "findings":[{"code":"visual.frame_edge"}]*4,
                                        "omittedFindings": 2}, "evidenceFixture": "x" * 65536},
                                }) for i in range(n)])
        with eng.connect() as conn:
            manifest_metadata_bytes = conn.execute(text("SELECT sum(length(CAST(request_data AS BLOB))) FROM render_jobs WHERE project_id=:pid"), {"pid":pid}).scalar()
        url=f"/api/projects/{pid}/renders"
        assert client.get(url).status_code == 200
        captured=[]
        def count(conn,cursor,stmt,params,ctx,many,captured=captured):
            if stmt.lstrip().upper().startswith("SELECT"):
                captured.append(tuple(column[0] for column in cursor.description))
        event.listen(eng,"after_cursor_execute",count)
        times=[]
        for _ in range(7):
            captured.clear()
            start=time.perf_counter()
            r=client.get(url)
            assert r.status_code == 200, r.text[:200]
            data=r.json()
            times.append((time.perf_counter()-start)*1000)
        event.remove(eng,"after_cursor_execute",count)
        bare_metadata = any(name in {"request_data", "render_jobs_request_data"} for cols in captured for name in cols)
        assert data[0]["visualFindingCount"] == 6
        sig=hashlib.sha256(json.dumps(data[:50],sort_keys=True,separators=(",",":")).encode()).hexdigest()
        print(json.dumps({"jobs_in_project": n,"returned":len(data),"median_http_and_decode_ms": round(statistics.median(times),3),
                          "body_bytes":len(r.content),"selects":len(captured),"full_request_data_column_bytes_transferred":manifest_metadata_bytes if bare_metadata else 0,
                          "first50_digest":sig}),flush=True)
    client.close()
    dispose_engines()
