from __future__ import annotations

import json
import tempfile
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import postgresql

from app import account_lifecycle, api_support, storage
from app.account_context import account_id
from app.artifact_storage import S3ArtifactStore, create_artifact_store
from app.db import session_scope
from app.main import app
from app.manage_accounts import create_account
from app.models import RenderJobRecord
from app.rendering import RenderManager
from app.schemas import ProjectAsset, ProjectDocument
from app.storage import edit_project_assets, get_project, save_project

ORIGIN = "https://studio.example.test"
PASSWORD = "test account password"


@pytest.fixture
def local_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(api_support, "render_manager", manager)
    return tmp_path


@pytest.fixture
def hosted_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_STORAGE_BYTES", "10")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(manager, "_submit_local", lambda _job_id: None)
    monkeypatch.setattr(api_support, "render_manager", manager)
    monkeypatch.setattr("app.hosted_controls._SlidingWindow.admit", lambda _self, _name, _client: None)
    return create_account("alice", PASSWORD), create_account("bob", PASSWORD)


def _hosted_client() -> TestClient:
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


def _sign_in(client: TestClient, username: str) -> None:
    response = client.post("/api/session/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrfToken"]


def test_project_and_scene_write_endpoints_reject_non_canonical_uuids_with_422(local_env) -> None:
    with TestClient(app) as client:
        for bad_id in ("not-a-uuid", "x" * 40, str(uuid4()).upper(), str(uuid4()).replace("-", "")):
            res = client.post("/api/projects", json={"id": bad_id, "name": "Bad ID"})
            assert res.status_code == 422, (bad_id, res.text)

        valid_id = str(uuid4())
        bad_active = client.post("/api/projects", json={
            "id": valid_id,
            "name": "Bad active scene",
            "activeSceneId": "legacy-scene",
        })
        assert bad_active.status_code == 422

        bad_scene = client.post("/api/projects", json={
            "id": valid_id,
            "name": "Bad scene list",
            "scenes": [{"id": "scene-1", "name": "Main"}],
        })
        assert bad_scene.status_code == 422

        created = client.post("/api/projects", json={"id": valid_id, "name": "Valid Project"})
        assert created.status_code == 201, created.text
        project = created.json()
        scene_id = project["scenes"][0]["id"]

        # Invalid body project ID -> 422; valid different UUID -> 409.
        assert client.put(f"/api/projects/{valid_id}", json={**project, "id": "bad-id"}).status_code == 422
        assert client.put(f"/api/projects/{valid_id}", json={**project, "id": str(uuid4())}).status_code == 409
        assert client.put(f"/api/projects/{valid_id}", json={**project, "activeSceneId": "bad-scene"}).status_code == 422
        bad_scene_update = {**project, "scenes": [{**project["scenes"][0], "id": "bad-scene"}]}
        assert client.put(f"/api/projects/{valid_id}", json=bad_scene_update).status_code == 422

        # Scene PUT rejects invalid body scene ID with 422 while keeping mismatch at 409.
        scene_url = f"/api/projects/{valid_id}/scenes/{scene_id}"
        assert client.put(scene_url, json={**project["scenes"][0], "id": "bad-scene"}).status_code == 422
        assert client.put(scene_url, json={**project["scenes"][0], "id": str(uuid4())}).status_code == 409


def test_read_endpoints_remain_tolerant_of_legacy_non_uuid_rows(local_env) -> None:
    legacy_project_id = str(uuid4())
    save_project(ProjectDocument.model_validate({
        "id": legacy_project_id,
        "name": "Legacy Row",
        "activeSceneId": "legacy-scene-id",
        "scenes": [{"id": "legacy-scene-id", "name": "Main"}],
    }))
    with TestClient(app) as client:
        fetched = client.get(f"/api/projects/{legacy_project_id}")
        assert fetched.status_code == 200
        assert fetched.json()["activeSceneId"] == "legacy-scene-id"
        listed = client.get("/api/projects")
        assert listed.status_code == 200
        assert any(item["id"] == legacy_project_id for item in listed.json())


def test_upload_prechecks_storage_quota_before_buffering_to_tmp(hosted_env) -> None:
    with _hosted_client() as alice:
        _sign_in(alice, "alice")
        project = alice.post("/api/projects", json={"id": str(uuid4()), "name": "Quota check"}).json()
        assets_url = f"/api/projects/{project['id']}/assets"

        # Fill exact quota (10 of 10 bytes used).
        first = alice.post(assets_url, files={"file": ("exact.bin", b"0123456789", "application/octet-stream")})
        assert first.status_code == 201, first.text

        with patch.object(tempfile, "NamedTemporaryFile", side_effect=AssertionError("must not buffer to /tmp")) as tmp_mock:
            rejected = alice.post(assets_url, files={"file": ("extra.bin", b"a", "application/octet-stream")})
        assert rejected.status_code == 429
        assert "storage is full" in rejected.json()["detail"].lower()
        tmp_mock.assert_not_called()


def test_upload_normalizes_and_validates_media_type(local_env) -> None:
    from app.routers.projects import _normalize_media_type

    assert _normalize_media_type("Text/Plain; charset=utf-8", "notes.txt") == "text/plain"
    assert _normalize_media_type("image/jpeg\r\nX-Injected: yes", "diagram.png") == "image/png"
    assert _normalize_media_type("text/plain; charset=utf-8\nEvil: 1", "raw.unknownext") == "application/octet-stream"
    assert _normalize_media_type("text/plain\x00", "notes.txt") == "text/plain"
    assert _normalize_media_type("application/" + ("a" * 120), "raw.unknownext") == "application/octet-stream"

    with TestClient(app) as client:
        project = client.post("/api/projects", json={"id": str(uuid4()), "name": "Mime tests"}).json()
        assets_url = f"/api/projects/{project['id']}/assets"

        with_params = client.post(
            assets_url,
            files={"file": ("notes.txt", b"hello", "Text/Plain; charset=utf-8")},
        )
        assert with_params.status_code == 201, with_params.text
        assert with_params.json()["mediaType"] == "text/plain"

        control_char = client.post(
            assets_url,
            files={"file": ("diagram.png", b"png", "image/jpeg\x07evil")},
        )
        assert control_char.status_code == 201, control_char.text
        assert control_char.json()["mediaType"] == "image/png"

        too_long_mime = "application/" + ("a" * 120)
        fallback_bin = client.post(
            assets_url,
            files={"file": ("payload.unknownext", b"bytes", too_long_mime)},
        )
        assert fallback_bin.status_code == 201, fallback_bin.text
        assert fallback_bin.json()["mediaType"] == "application/octet-stream"

        invalid_syntax = client.post(
            assets_url,
            files={"file": ("raw.unknownext", b"bytes", "not-a-valid-mime")},
        )
        assert invalid_syntax.status_code == 201, invalid_syntax.text
        assert invalid_syntax.json()["mediaType"] == "application/octet-stream"


def test_upload_treats_empty_max_asset_bytes_env_as_default(local_env, monkeypatch) -> None:
    from app.routers.projects import _max_asset_bytes

    monkeypatch.setenv("MANIM_STUDIO_MAX_ASSET_BYTES", "")
    assert _max_asset_bytes() == 100 * 1024 * 1024
    monkeypatch.setenv("MANIM_STUDIO_MAX_ASSET_BYTES", "   ")
    assert _max_asset_bytes() == 100 * 1024 * 1024
    monkeypatch.setenv("MANIM_STUDIO_MAX_ASSET_BYTES", " 2048 ")
    assert _max_asset_bytes() == 2048


def test_save_project_uses_for_update_and_preserves_assets_under_concurrency(local_env) -> None:
    # Verify PostgreSQL statement emitted by save_project includes FOR UPDATE.
    captured_statements: list[object] = []
    real_session_scope = storage.session_scope

    class SpySession:
        def __init__(self, inner) -> None:
            self._inner = inner

        def scalar(self, statement, *args, **kwargs):
            captured_statements.append(statement)
            return self._inner.scalar(statement, *args, **kwargs)

        def __getattr__(self, name: str):
            return getattr(self._inner, name)

    @contextmanager
    def spy_scope():
        with real_session_scope() as session:
            yield SpySession(session)

    project_id = str(uuid4())
    initial = ProjectDocument(id=project_id, name="Concurrent project")
    save_project(initial)

    with patch.object(storage, "session_scope", spy_scope):
        save_project(ProjectDocument(id=project_id, name="Renamed", assets=[]))

    assert len(captured_statements) == 1
    compiled = str(captured_statements[0].compile(dialect=postgresql.dialect()))
    assert "FOR UPDATE" in compiled

    # Direct save_project in local mode also preserves stored.assets even if caller sends empty/forged assets.
    with edit_project_assets(project_id) as assets:
        assets.append(ProjectAsset(
            id=str(uuid4()), name="keep.txt", mediaType="text/plain", location="local://keep", sizeBytes=4,
        ))
    updated = save_project(ProjectDocument(id=project_id, name="Local update", assets=[]))
    assert len(updated.assets) == 1
    assert updated.assets[0].name == "keep.txt"

    # Concurrent SQLite project updates and asset edits must not raise "database is locked" or lose assets.
    errors: list[BaseException] = []

    def edit_assets_worker(index: int) -> None:
        try:
            with edit_project_assets(project_id) as assets:
                assets.append(ProjectAsset(
                    id=str(uuid4()),
                    name=f"asset-{index}.txt",
                    mediaType="text/plain",
                    location=f"local://asset-{index}",
                    sizeBytes=1,
                ))
        except BaseException as exc:
            errors.append(exc)

    def save_project_worker(index: int) -> None:
        try:
            current = get_project(project_id)
            assert current is not None
            save_project(current.model_copy(update={"name": f"Update {index}"}))
        except BaseException as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = []
        for idx in range(12):
            futures.append(pool.submit(edit_assets_worker, idx))
            futures.append(pool.submit(save_project_worker, idx))
        for future in futures:
            future.result(timeout=20)

    assert errors == []
    final_project = get_project(project_id)
    assert final_project is not None
    assert len(final_project.assets) == 13


def test_create_artifact_store_configures_s3_timeouts_and_retries(monkeypatch) -> None:
    monkeypatch.setenv("MANIM_STUDIO_ARTIFACT_STORE", "s3")
    monkeypatch.setenv("MANIM_STUDIO_S3_BUCKET", "studio-artifacts")
    monkeypatch.setenv("MANIM_STUDIO_S3_ADDRESSING_STYLE", "virtual")
    fake_client = Mock()
    with patch("boto3.client", return_value=fake_client) as client_factory:
        store = create_artifact_store()

    assert isinstance(store, S3ArtifactStore)
    cfg = client_factory.call_args.kwargs["config"]
    assert cfg.connect_timeout == 10
    assert cfg.read_timeout == 30
    assert cfg.retries == {"max_attempts": 3, "mode": "standard"}
    assert cfg.s3 == {"addressing_style": "virtual"}


def test_export_closes_db_session_before_streaming_files_and_handles_missing_account(hosted_env, tmp_path) -> None:
    alice_id, _ = hosted_env
    with _hosted_client() as alice:
        _sign_in(alice, "alice")
        project = alice.post("/api/projects", json={"id": str(uuid4()), "name": "Export project"}).json()
        upload = alice.post(f"/api/projects/{project['id']}/assets", files={"file": ("doc.txt", b"data", "text/plain")})
        assert upload.status_code == 201

    job_id = str(uuid4())
    job_dir = api_support.render_manager._job_dir(job_id)
    job_dir.mkdir(parents=True)
    (job_dir / "output.mp4").write_bytes(b"mp4bytes")
    (job_dir / "render.log").write_text("done\n", encoding="utf-8")
    now = datetime.now(UTC)
    token = account_id.set(alice_id)
    try:
        with session_scope() as session:
            session.add(RenderJobRecord(
                id=job_id,
                project_id=project["id"],
                status="succeeded",
                quality="preview",
                created_at=now,
                updated_at=now,
                request_data={"sceneName": "Main"},
                cancel_requested=False,
                artifact_path=str(job_dir / "output.mp4"),
                logs_path=str(job_dir / "render.log"),
            ))
    finally:
        account_id.reset(token)

    session_open_during_stream: list[bool] = []
    real_session_scope = account_lifecycle.session_scope
    active_sessions = 0

    @contextmanager
    def tracked_session_scope():
        nonlocal active_sessions
        active_sessions += 1
        try:
            with real_session_scope() as session:
                yield session
        finally:
            active_sessions -= 1

    real_copy_stored = account_lifecycle._copy_stored

    def spy_copy_stored(archive, location, name):
        session_open_during_stream.append(active_sessions > 0)
        return real_copy_stored(archive, location, name)

    export_path = tmp_path / "export-test.zip"
    with patch.object(account_lifecycle, "session_scope", tracked_session_scope), \
            patch.object(account_lifecycle, "_copy_stored", side_effect=spy_copy_stored):
        account_lifecycle._write_export(alice_id, export_path)

    assert session_open_during_stream
    assert all(is_open is False for is_open in session_open_during_stream)
    with zipfile.ZipFile(export_path) as archive:
        assert json.loads(archive.read("account.json"))["username"] == "alice"
        assert archive.read(f"renders/{job_id}/output.mp4") == b"mp4bytes"

    # Missing account raises LookupError and HTTP endpoint maps LookupError to 404.
    with pytest.raises(LookupError, match="Account not found"):
        account_lifecycle._write_export(str(uuid4()), tmp_path / "missing.zip")

    with _hosted_client() as alice:
        _sign_in(alice, "alice")
        with patch("app.routers.account.export_account", side_effect=LookupError("Account not found.")):
            res = alice.get("/api/account/export")
        assert res.status_code == 404
        assert "Account not found" in res.json()["detail"]


def test_per_account_export_lock_prevents_single_user_from_exhausting_global_slots(hosted_env, tmp_path) -> None:
    alice_id, bob_id = hosted_env
    alice_started = threading.Event()
    release_alice = threading.Event()
    bob_completed = threading.Event()

    def slow_write_export(owner: str, path: Path) -> None:
        if owner == alice_id:
            alice_started.set()
            assert release_alice.wait(timeout=10)
        else:
            bob_completed.set()
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("account.json", json.dumps({"id": owner}))

    with patch.object(account_lifecycle, "_write_export", side_effect=slow_write_export), \
            ThreadPoolExecutor(max_workers=2) as pool:
        first_alice = pool.submit(account_lifecycle.export_account, alice_id)
        assert alice_started.wait(timeout=5)
        try:
            # Same user cannot start a second concurrent export and consume the 2nd global slot.
            with pytest.raises(account_lifecycle.ExportBusy):
                account_lifecycle.export_account(alice_id)

            # A different user can still use the 2nd global slot while Alice's export is in flight.
            bob_path = account_lifecycle.export_account(bob_id)
            assert bob_completed.is_set()
            bob_path.unlink(missing_ok=True)
        finally:
            release_alice.set()
        alice_path = first_alice.result(timeout=10)
        alice_path.unlink(missing_ok=True)
