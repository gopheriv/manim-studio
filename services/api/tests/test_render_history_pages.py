"""Render-history compatibility: compare full legacy jobs with the actual paginated HTTP response."""
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select

from app.db import engine_for_url, session_scope
from app.main import create_app
from app.manage_accounts import create_account
from app.models import RenderJobRecord as Job
from app.rendering import job_response
from app.rendering.repository import RenderRepository

STAMP = datetime(2026, 1, 2, 12, 34, 56, 123456, tzinfo=UTC)
ORIGIN = "https://history.example.test"
PASSWORD = "history test password"


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    # Never consult an inherited developer database or run the render recovery worker for seeded jobs.
    monkeypatch.setenv("DATABASE_URL", "sqlite+pysqlite:///" + (tmp_path / "history.db").as_posix())
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "true")
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("MANIM_STUDIO_CORS_ORIGINS", ORIGIN)
    monkeypatch.delenv("MANIM_STUDIO_API_TOKEN", raising=False)


def sign_in(client, username):
    res = client.post("/api/session/login", json={"username": username, "password": PASSWORD},
                      headers={"Origin": ORIGIN})
    assert res.status_code == 200, res.text
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": res.json()["csrfToken"]})


def project(client):
    response = client.post("/api/projects", json={"name": "History fixture"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def record(pid, index, *, metadata=None, status="succeeded", owner=None, stamp=STAMP):
    return Job(id=str(UUID(int=index)), project_id=pid, owner_id=owner, quality="preview", status=status,
               created_at=stamp, updated_at=stamp + timedelta(seconds=1), message=f"Render {index}",
               request_data={} if metadata is None else metadata, logs_path="fixture-only")


@contextmanager
def selected_columns():
    engine = engine_for_url()
    selected = []

    def capture(_conn, cursor, stmt, _params, _context, _many):
        if stmt.lstrip().upper().startswith("SELECT"):
            selected.append(tuple(c[0] for c in cursor.description))

    event.listen(engine, "after_cursor_execute", capture)
    try:
        yield selected
    finally:
        event.remove(engine, "after_cursor_execute", capture)


@pytest.mark.parametrize("hosted", [False, True], ids=["local", "hosted"])
def test_list_matches_all_legacy_fields_without_loading_source_documents(isolated, monkeypatch, hosted):
    if hosted:
        monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    with closing(TestClient(create_app(), base_url=ORIGIN)) as client:
        owner = create_account("history-user", PASSWORD) if hosted else None
        if hosted:
            sign_in(client, "history-user")
        pid = project(client)
        large_source = "not-a-history-field" * 4096
        rich = {
            "sceneId": "proof", "sceneName": "Δ and ½", "revision": "rev-a", "renderAttempts": 2,
            "hasAudio": True, "hasSubtitles": True, "renderBudgetSeconds": 300,
            "renderBudgetDeadline": "2026-01-02T18:35:56.123456+06:00",
            "diagnostics": [{"code": "fixture.warning", "message": "Check label", "nodeId": "n1",
                             "start": 0.0, "end": 1.5, "parameters": ["opacity"]}],
            "graph": large_source,
            "manifest": {"schemaVersion": "m2m.artifact.v1", "extra": large_source,
                         "visualReport": {"status": "findings", "findings": [{"text": large_source}, {}],
                                          "omittedFindings": 5}},
        }
        with session_scope() as session:
            session.add_all([
                record(pid, 1, status="queued", owner=owner),
                record(pid, 2, status="running", owner=owner),  # older jobs omit renderStage
                record(pid, 3, status="running", owner=owner, metadata={**rich, "renderStage": "verifying"}),
                record(pid, 4, status="failed", owner=owner, metadata=rich),
                record(pid, 5, status="cancelled", owner=owner),
                record(pid, 6, owner=owner, metadata={"manifest": None}),
                record(pid, 7, owner=owner, metadata={"manifest": {}}),
                record(pid, 8, owner=owner, metadata={"manifest": {"other": 0}}),
                record(pid, 9, owner=owner, metadata=rich),
            ])
        with session_scope() as session:
            expected = [job_response(RenderRepository.job_from_record(row)).model_dump(mode="json", by_alias=True)
                        for row in session.scalars(select(Job).where(Job.project_id == pid).order_by(Job.id.desc()))]
        with selected_columns() as columns:
            response = client.get(f"/api/projects/{pid}/renders")
        assert response.status_code == 200, response.text
        assert response.json() == expected
        assert response.json()[0]["visualFindingCount"] == 7
        assert "x-next-cursor" not in response.headers
        assert any("brief" in row for row in columns)  # actually observed the render-query projection
        assert not {"request_data", "render_jobs_request_data", "document", "projects_document"}.intersection(
            name for row in columns for name in row
        )


def test_history_keyset_uses_id_to_break_ties_and_survives_deleting_boundary(isolated):
    with closing(TestClient(create_app())) as client:
        pid = project(client)
        other = project(client)
        url = f"/api/projects/{pid}/renders"
        with session_scope() as session:
            session.add_all(record(pid, i) for i in range(1, 104))
        for bad in (0, 101, -1, "many"):
            assert client.get(url, params={"limit": bad}).status_code == 422
        for bad in ("", "invalid", "z" * 129, f"{pid}|not-a-date|{uuid4()}", f"{pid}|{STAMP.isoformat()}|bad-id"):
            assert client.get(url, params={"cursor": bad}).status_code == 422
        assert client.get(f"/api/projects/{uuid4()}/renders").status_code == 404
        assert len(client.get(url, params={"limit": 100}).json()) == 100
        first = client.get(url, headers={"Origin": ORIGIN})
        assert first.status_code == 200
        rows = first.json()
        assert len(rows) == 50
        cursor = first.headers["X-Next-Cursor"]
        assert "x-next-cursor" in {h.strip().lower() for h in first.headers["access-control-expose-headers"].split(",")}
        assert client.get(f"/api/projects/{other}/renders", params={"cursor": cursor}).status_code == 422
        with session_scope() as session:
            session.delete(session.get(Job, rows[-1]["id"]))
            session.add(record(pid, 104, stamp=STAMP + timedelta(minutes=1)))
        for count in (17, 17, 17, 2):
            page = client.get(url, params={"cursor": cursor, "limit": 17})
            assert page.status_code == 200
            assert len(page.json()) == count
            rows.extend(page.json())
            cursor = page.headers.get("X-Next-Cursor")
        assert cursor is None
        assert [row["id"] for row in rows] == [str(UUID(int=i)) for i in reversed(range(1, 104))]
        assert client.get(url, params={"limit": 1}).json()[0]["id"] == str(UUID(int=104))


def test_hosted_history_checks_both_project_and_job_owner_on_continuation(isolated, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    app = create_app()
    with closing(TestClient(app, base_url=ORIGIN)) as alice, closing(TestClient(app, base_url=ORIGIN)) as bob:
        a, b = create_account("alice", PASSWORD), create_account("bob", PASSWORD)
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        first, second = project(alice), project(bob)
        with session_scope() as session:
            session.add_all([record(first, 1, owner=a), record(first, 3, owner=a), record(second, 4, owner=b),
                             record(first, 2, owner=b)])  # imported project/child ownership can disagree
        url = f"/api/projects/{first}/renders"
        one = alice.get(url, params={"limit": 1})
        assert one.status_code == 200 and one.json()[0]["id"] == str(UUID(int=3))
        cursor = one.headers["X-Next-Cursor"]
        two = alice.get(url, params={"limit": 1, "cursor": cursor})
        assert two.status_code == 200 and two.json()[0]["id"] == str(UUID(int=1))
        assert "X-Next-Cursor" not in two.headers
        assert bob.get(url, params={"cursor": cursor}).status_code == 404
        other_url = f"/api/projects/{second}/renders"
        assert bob.get(other_url, params={"cursor": cursor}).status_code == 422
        # A cursor is only a position, not an authorization token. Relabeling it cannot grant access.
        relabeled = cursor.replace(first, second, 1)
        assert bob.get(other_url, params={"cursor": relabeled}).json() == []
        assert alice.get(other_url, params={"cursor": relabeled}).status_code == 404

def test_deep_cursor_seeks_into_sqlite_composite_index(isolated):
    # A logically equivalent OR predicate can traverse every earlier job in this project.
    # Verify the real SQL handed to the driver, with the real parameter types and projection.
    with closing(TestClient(create_app())) as client:
        pid = project(client)
        with session_scope() as session:
            session.add_all(record(pid, i) for i in range(1, 105))
        url = f"/api/projects/{pid}/renders"
        boundary = client.get(url, params={"limit": 100}).headers["X-Next-Cursor"]
        statements = []

        def capture(_conn, _cursor, sql, params, _ctx, _many):
            if "FROM render_jobs" in sql and "ORDER BY" in sql:
                statements.append((sql, params))

        engine = engine_for_url()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            response = client.get(url, params={"cursor": boundary})
            assert response.status_code == 200 and len(response.json()) == 4
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        (sql, params), = statements
        with engine.connect() as connection:
            plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + sql, params).all()
        # A range on the timestamp (or on both columns) indicates an index seek, not a project-wide scan.
        assert any("ix_render_jobs_project_created" in detail and "created_at" in detail
                   for _, _, _, detail in plan), plan
