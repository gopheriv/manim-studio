"""Project metadata projections stay exact and account scoped, without hydrating other scenes."""
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event

from app.account_context import account_id
from app.account_quotas import storage_usage
from app.db import engine_for_url, session_scope
from app.main import app
from app.manage_accounts import create_account
from app.models import RenderJobRecord
from app.schemas import ProjectAsset, ProjectDocument
from app.storage import edit_project_assets, get_project, list_project_summaries, project_exists, save_project


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///" + (tmp_path / "projects.sqlite").as_posix())
    monkeypatch.setenv("MANIM_STUDIO_DATABASE_AUTO_CREATE", "true")
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.delenv("MANIM_STUDIO_API_TOKEN", raising=False)
    return tmp_path


@contextmanager
def queries():
    statements = []
    engine = engine_for_url()

    def capture(_conn, _cursor, statement, _params, _ctx, _many):
        if statement.lstrip().lower().startswith("select"):
            statements.append(statement.lower())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", capture)


def asset(size):
    return ProjectAsset(name="audio.wav", mediaType="audio/wav", location="fixture/audio.wav", sizeBytes=size)


def test_summary_api_is_opt_in_and_tracks_scene_lifecycle_without_full_table_reads(isolated):
    with TestClient(app) as client:
        created = client.post("/api/projects", json={"name": "Lesson", "assets": [asset(123).model_dump(by_alias=True)]})
        assert created.status_code == 201
        doc = created.json()
        assert doc["assets"] == []  # Client-supplied quota metadata is not authoritative.
        url = "/api/projects/" + doc["id"]
        for suffix in ("", "?summary=false"):
            assert client.get("/api/projects" + suffix).json() == [doc]

        def summary():
            with queries() as sql:
                response = client.get("/api/projects?summary=true")
                assert response.status_code == 200
            assert len(sql) == 1 and "projects.document" not in sql[0]
            return response.json()

        assert summary() == [{"id": doc["id"], "name": "Lesson", "updatedAt": doc["updatedAt"], "sceneCount": 1}]
        scene = client.post(url + "/scenes", json={"name": "Another scene"})
        assert scene.status_code == 201 and summary()[0]["sceneCount"] == 2
        current = client.get(url).json()
        assert client.put(url, json={**current, "name": "Renamed", "assets": [asset(999).model_dump(by_alias=True)]}).status_code == 200
        assert summary()[0]["name"] == "Renamed" and summary()[0]["sceneCount"] == 2
        assert client.get(url).json()["assets"] == []
        assert client.delete(url + "/scenes/" + scene.json()["id"]).status_code == 204 and summary()[0]["sceneCount"] == 1
        assert client.delete(url).status_code == 204 and summary() == []


def test_published_artifact_bytes_above_two_gib(isolated):
    # No large file required: the verified manifest is the authoritative byte count.
    with session_scope() as session:
        now = datetime.now(UTC)
        for size, path in [(2**32 + 3, "first.mp4"), (7, "second.mp4"), (11, None)]:
            session.add(RenderJobRecord(id=str(uuid4()), status="completed", quality="low",
                                        created_at=now, updated_at=now, artifact_path=path, logs_path="fixture.log",
                                        request_data={"manifest": {"verification": {"sizeBytes": size}}}))
        session.flush()
        assert storage_usage(session, None) == (0, 2**32 + 10)


def test_disk_import_quota_preservation_and_rollback(isolated):
    legacy = ProjectDocument(name="Legacy flat scene", assets=[asset(None), asset(2**32 + 7)])
    path = isolated / "projects" / "old-project.json"
    path.parent.mkdir()
    path.write_text(legacy.model_dump_json(by_alias=True, exclude={"scenes"}), encoding="utf-8")
    assert list_project_summaries()[0].scene_count == 1

    def used():
        with queries() as sql, session_scope() as session:
            result = storage_usage(session, None)
        assert all("projects.document" not in stmt for stmt in sql)
        return result

    assert used() == (2**32 + 7, 0)
    with pytest.raises(RuntimeError, match="rollback"):
        with edit_project_assets(legacy.id) as assets:
            assets.clear()
            raise RuntimeError("rollback")
    assert used() == (2**32 + 7, 0) and len(get_project(legacy.id).assets) == 2
    with edit_project_assets(legacy.id) as assets:
        assets.append(asset(5))
    assert used() == (2**32 + 12, 0)
    saved = save_project(legacy.model_copy(update={"name": "Renamed", "assets": []}))
    assert len(saved.assets) == 3 and used() == (2**32 + 12, 0)
    with edit_project_assets(legacy.id) as assets:
        assets.pop(1)
    assert used() == (5, 0)


def test_owner_scoping_applies_to_scalar_projections(isolated):
    alice = create_account("alice", "test account password")
    bob = create_account("bob", "test account password")
    ids = {}
    for owner, size in [(alice, 4), (bob, 8)]:
        token = account_id.set(owner)
        try:
            project = save_project(ProjectDocument(id=str(uuid4()), name=owner, assets=[asset(size)]))
            ids[owner] = project.id
        finally:
            account_id.reset(token)
    for owner, other, size in [(alice, bob, 4), (bob, alice, 8)]:
        token = account_id.set(owner)
        try:
            with queries() as sql:
                assert [row.id for row in list_project_summaries()] == [ids[owner]]
                assert project_exists(ids[owner]) and not project_exists(ids[other])
                with session_scope() as session:
                    assert storage_usage(session, owner) == (size, 0)
            assert all("projects.document" not in stmt for stmt in sql)
        finally:
            account_id.reset(token)
