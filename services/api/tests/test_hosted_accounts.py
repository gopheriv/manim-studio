from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from app import api_support
from app.account_context import account_id
from app.account_quotas import RenderAccountBusy, release_render_slot, reserve_ai_call, reserve_render_slot, settle_ai_call
from app.db import engine_for_url, session_scope
from app.main import app
from app.manage_accounts import assign_legacy, create_account
from app.models import ProposalRunRecord
from app.rendering import RenderManager
from app.schemas import ProjectDocument
from app.storage import save_project

ORIGIN = "https://studio.example.test"
PASSWORD = "test account password"


@pytest.fixture
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_QUEUED_RENDERS", "1")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_STORAGE_BYTES", "12")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(manager, "_submit_local", lambda _job_id: None)
    monkeypatch.setattr(api_support, "render_manager", manager)
    return create_account("alice", PASSWORD), create_account("bob", PASSWORD)


def sign_in(client, username):
    response = client.post("/api/session/login", json={"username": username, "password": PASSWORD},
                           headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("__host-manim-studio", "httponly", "secure", "samesite=strict"))
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrfToken"]})


def test_browser_sessions_and_every_owned_endpoint(hosted):
    alice_id, _ = hosted
    with TestClient(app, base_url=ORIGIN) as alice, TestClient(app, base_url=ORIGIN) as bob:
        assert alice.get("/api/projects").status_code == 401
        assert alice.post("/api/session/login", json={"username": "alice", "password": PASSWORD}).status_code == 403
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        assert alice.get("/api/session").headers["cache-control"] == "private, no-store"
        assert alice.post("/api/session/signup").status_code == 404
        assert alice.post("/api/projects", headers={"X-CSRF-Token": "0" * 64}, json={}).status_code == 403
        assert alice.post("/api/projects", headers={"Origin": "https://elsewhere.test"}, json={}).status_code == 403

        project = alice.get("/api/examples").json()[0]
        project.update(id=str(uuid4()), name="Alice's scene")
        response = alice.post("/api/projects", json=project)
        assert response.status_code == 201, response.text
        project = response.json()
        project_url = f"/api/projects/{project['id']}"
        scene_url = f"{project_url}/scenes/{project['activeSceneId']}"
        assert alice.get(scene_url).status_code == 200
        assert alice.get(f"{scene_url}/revisions").status_code == 200
        assert bob.get("/api/projects").json() == []
        assert bob.put(project_url, json=project).status_code == 404
        assert bob.delete(project_url).status_code == 404
        assert bob.delete(scene_url).status_code == 404
        assert bob.post("/api/graphs/compile", json={"graph": project["graph"], "timeline": project["timeline"],
                        "scene": project["scene"], "projectId": project["id"]}).status_code == 404

        assets_url = f"{project_url}/assets"
        upload = alice.post(assets_url, files={"file": ("note.txt", b"secret", "text/plain")})
        assert upload.status_code == 201, upload.text
        asset_url = f"{assets_url}/{upload.json()['id']}"
        assert alice.get(asset_url).content == b"secret"
        assert bob.delete(asset_url).status_code == 404
        assert alice.post(assets_url, files={"file": ("quota.txt", b"0123456", "text/plain")}).status_code == 429

        library = "/api/library/components"
        template = alice.post(library, json={"name": "Private template", "description": "Private description", "tags": [],
                                            "graph": project["graph"], "timeline": project["timeline"]})
        assert template.status_code == 201, template.text
        template_url = f"{library}/{template.json()['id']}"
        assert bob.get(library).json() == []
        assert bob.delete(template_url).status_code == 404
        assert alice.get(template_url).status_code == 200

        run_id = str(uuid4())
        now = datetime.now(UTC)
        token = account_id.set(alice_id)
        try:
            with session_scope() as session:
                session.add(ProposalRunRecord(id=run_id, status="created", created_at=now, updated_at=now,
                                              expires_at=now + timedelta(minutes=5), context={"mode": "generate"}))
        finally:
            account_id.reset(token)
        run_url = f"/api/ai/proposal-runs/{run_id}"
        assert alice.get(run_url).status_code == 200
        for route in ("reject", "stop", "render"):
            denied = bob.post(f"{run_url}/{route}", json={"status": "cancelled"})
            assert denied.status_code == 404, denied.text
        assert alice.get(run_url).json()["status"] == "created"

        payload = {key: project[key] for key in ("graph", "scene", "timeline")}
        response = alice.post("/api/renders", json={**payload, "projectId": project["id"], "sceneId": project["activeSceneId"]})
        assert response.status_code == 202, response.text
        render_url = f"/api/renders/{response.json()['id']}"
        for url in (project_url, scene_url, f"{scene_url}/revisions", assets_url, asset_url, template_url,
                    f"{project_url}/renders", run_url, render_url, f"{render_url}/logs", f"{render_url}/manifest",
                    f"{render_url}/artifacts", f"{render_url}/vision-review"):
            result = bob.get(url)
            assert result.status_code == 404, (url, result.text)
        assert bob.post(f"{render_url}/cancel").status_code == 404
        assert alice.get(render_url).json()["status"] == "queued"
        saved_cookie = alice.cookies.get("__Host-manim-studio")
        assert alice.post("/api/session/logout").status_code == 204
        assert alice.get(project_url, headers={"Cookie": f"__Host-manim-studio={saved_cookie}"}).status_code == 401


def test_render_retries_and_quota_are_scoped_and_atomic(hosted):
    with TestClient(app, base_url=ORIGIN) as alice, TestClient(app, base_url=ORIGIN) as bob:
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        example = alice.get("/api/examples").json()[0]
        payload = {key: example[key] for key in ("graph", "scene", "timeline")}
        keys = [str(uuid4()), str(uuid4())]

        def submit(client, key):
            return client.post("/api/renders", headers={"Idempotency-Key": key}, json=payload)

        with ThreadPoolExecutor(2) as executor:
            results = list(executor.map(lambda key: submit(alice, key), keys))
        assert sorted(result.status_code for result in results) == [202, 429]
        index = next(index for index, response in enumerate(results) if response.status_code == 202)
        job = results[index].json()["id"]
        assert submit(alice, keys[index]).json()["id"] == job
        assert submit(bob, keys[index]).json()["id"] != job
        assert alice.post(f"/api/renders/{job}/cancel").status_code == 200
        assert submit(alice, keys[1 - index]).status_code == 202


def test_admin_assigns_legacy_project_and_ai_spend_settles(hosted, monkeypatch):
    alice_id, bob_id = hosted
    with TestClient(app, base_url=ORIGIN) as alice, TestClient(app, base_url=ORIGIN) as bob:
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        payload = alice.get("/api/examples").json()[0]
        payload["id"] = str(uuid4())
        save_project(ProjectDocument.model_validate(payload))
        url = f"/api/projects/{payload['id']}"
        assert alice.get(url).status_code == 404
        assert assign_legacy("alice")["projects"] == 1
        assert alice.get(url).status_code == 200
        assert bob.get(url).status_code == 404

    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_BILLING_MODEL", "tested-model")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("MANIM_STUDIO_MODEL_OUTPUT_USD_PER_MILLION", "2")
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_AI_MICROUSD_PER_DAY", "50")
    token = account_id.set(alice_id)
    try:
        reserved = reserve_ai_call("tested-model", 10, 20)
        with pytest.raises(HTTPException, match="daily AI budget"):
            reserve_ai_call("tested-model", 1, 0)
        settle_ai_call(reserved, "tested-model", {"input_tokens": 10, "output_tokens": 5})
        assert reserve_ai_call("tested-model", 10, 10) is not None
    finally:
        account_id.reset(token)
    token = account_id.set(bob_id)
    try:
        assert reserve_ai_call("tested-model", 10, 20) is not None
    finally:
        account_id.reset(token)


def test_render_slot_stays_occupied_until_native_cleanup(hosted):
    alice_id, bob_id = hosted
    first, second, other = (str(uuid4()) for _ in range(3))
    with session_scope() as session:
        reserve_render_slot(session, alice_id, first, 2)
        reserve_render_slot(session, bob_id, other, 2)
    with pytest.raises(RenderAccountBusy), session_scope() as session:
        reserve_render_slot(session, alice_id, second, 2)
    release_render_slot(first)
    with session_scope() as session:
        reserve_render_slot(session, alice_id, second, 2)


def test_alembic_preserves_existing_rows_on_upgrade_and_downgrade(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_AUTO_CREATE_SCHEMA", "false")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    api_dir = Path(__file__).resolve().parents[1]
    config = Config(str(api_dir / "alembic.ini"))
    config.set_main_option("script_location", str(api_dir / "migrations"))
    command.upgrade(config, "20261112_0005")
    engine = engine_for_url()
    with engine.begin() as transaction:
        transaction.execute(text("INSERT INTO projects(id,name,schema_version,document,created_at,updated_at) "
                                 "VALUES ('legacy','Saved project','1.0.0','{}',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"))
    command.upgrade(config, "head")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT name, owner_id FROM projects WHERE id='legacy'")).one() == ("Saved project", None)
    command.downgrade(config, "20261112_0005")
    assert "owner_id" not in {column["name"] for column in inspect(engine).get_columns("projects")}
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT name FROM projects WHERE id='legacy'")) == "Saved project"
