"""People can see what uses their storage and free it by deleting renders, including orphaned ones."""
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app import api_support
from app.account_context import account_id
from app.db import session_scope
from app.main import app
from app.manage_accounts import create_account
from app.models import RenderJobRecord
from app.rendering import RenderManager

ORIGIN = "https://studio.example.test"
PASSWORD = "test account password"


@pytest.fixture
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("MANIM_STUDIO_ACCOUNT_STORAGE_BYTES", "20")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(manager, "_submit_local", lambda _job_id: None)
    monkeypatch.setattr(api_support, "render_manager", manager)
    return create_account("alice", PASSWORD), create_account("bob", PASSWORD)


def sign_in(client, username):
    response = client.post("/api/session/login", json={"username": username, "password": PASSWORD}, headers={"Origin": ORIGIN})
    assert response.status_code == 200, response.text
    client.headers.update({"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrfToken"]})


def finished_render(owner: str, project_id: str | None = None, size: int = 5) -> str:
    """Store a completed render the way the worker publishes one, without running ManimCE."""
    job_id = str(uuid4())
    job_dir = api_support.render_manager._job_dir(job_id)
    job_dir.mkdir(parents=True)
    video = job_dir / "output.mp4"
    video.write_bytes(b"m" * size)
    (job_dir / "manifest.json").write_text("{}")
    (job_dir / "render.log").write_text("Render completed.\n")
    now = datetime.now(UTC)
    token = account_id.set(owner)
    try:
        with session_scope() as session:
            session.add(RenderJobRecord(
                id=job_id, project_id=project_id, status="succeeded", quality="preview", created_at=now, updated_at=now,
                request_data={"sceneName": "Main", "manifest": {"verification": {"sizeBytes": size}}},
                cancel_requested=False, artifact_path=str(video), logs_path=str(job_dir / "render.log"),
            ))
    finally:
        account_id.reset(token)
    return job_id


def create_project(client, name: str) -> dict:
    project = client.get("/api/examples").json()[0]
    project.update(id=str(uuid4()), name=name)
    response = client.post("/api/projects", json=project)
    assert response.status_code == 201, response.text
    return response.json()


def test_usage_lists_every_stored_mp4_and_deleting_one_frees_its_space(hosted):
    alice_id, bob_id = hosted
    with TestClient(app, base_url=ORIGIN) as alice, TestClient(app, base_url=ORIGIN) as bob:
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        project = create_project(alice, "Alice's scene")
        upload = alice.post(f"/api/projects/{project['id']}/assets", files={"file": ("note.txt", b"123456", "text/plain")})
        assert upload.status_code == 201, upload.text
        saved = finished_render(alice_id, project["id"], size=5)
        orphan = finished_render(alice_id, None, size=4)  # An unsaved draft's render has no project to list it under.
        bobs = finished_render(bob_id, None, size=3)

        usage = alice.get("/api/account/storage").json()
        assert (usage["usedBytes"], usage["assetBytes"], usage["renderBytes"], usage["limitBytes"]) == (15, 6, 9, 20)
        listed = {item["id"]: item for item in usage["renders"]}
        assert set(listed) == {saved, orphan}
        assert listed[saved]["projectName"] == "Alice's scene"
        assert listed[saved]["sizeBytes"] == 5 and listed[saved]["sceneName"] == "Main"
        assert listed[orphan]["projectId"] is None and listed[orphan]["projectName"] is None
        assert listed[orphan]["artifactUrl"] == f"/api/renders/{orphan}/artifacts"

        assert bob.delete(f"/api/renders/{saved}").status_code == 404
        assert alice.delete(f"/api/renders/{bobs}").status_code == 404
        assert alice.delete("/api/renders/not-a-render").status_code == 404
        assert bob.get("/api/account/storage").json()["usedBytes"] == 3

        assert alice.delete(f"/api/renders/{orphan}").status_code == 204
        assert not api_support.render_manager._job_dir(orphan).exists()
        assert alice.get(f"/api/renders/{orphan}").status_code == 404
        assert alice.delete(f"/api/renders/{orphan}").status_code == 404
        usage = alice.get("/api/account/storage").json()
        assert (usage["usedBytes"], [item["id"] for item in usage["renders"]]) == (11, [saved])
        assert api_support.render_manager._job_dir(bobs).is_dir()


def test_active_renders_cannot_be_deleted_and_full_storage_refuses_new_renders(hosted):
    alice_id, _ = hosted
    with TestClient(app, base_url=ORIGIN) as alice:
        sign_in(alice, "alice")
        example = alice.get("/api/examples").json()[0]
        payload = {key: example[key] for key in ("graph", "scene", "timeline")}
        queued = alice.post("/api/renders", json=payload)
        assert queued.status_code == 202, queued.text
        refused = alice.delete(f"/api/renders/{queued.json()['id']}")
        assert refused.status_code == 409 and "Cancel this render" in refused.json()["detail"]
        assert alice.post(f"/api/renders/{queued.json()['id']}/cancel").status_code == 200
        assert alice.delete(f"/api/renders/{queued.json()['id']}").status_code == 204

        finished_render(alice_id, None, size=20)
        full = alice.post("/api/renders", json=payload)
        assert full.status_code == 429
        assert "storage is full" in full.json()["detail"] and "Storage in the History tab" in full.json()["detail"]


def test_renders_of_a_deleted_project_stay_listed_and_can_be_freed(hosted):
    alice_id, _ = hosted
    with TestClient(app, base_url=ORIGIN) as alice:
        sign_in(alice, "alice")
        project = create_project(alice, "Short-lived")
        kept = create_project(alice, "Kept")
        orphaned = finished_render(alice_id, project["id"], size=7)
        kept_render = finished_render(alice_id, kept["id"], size=2)

        assert alice.delete(f"/api/projects/{project['id']}").status_code == 204
        # Render history is durable, so the MP4 still counts, but it is listed where it can be deleted.
        listed = {item["id"]: item for item in alice.get("/api/account/storage").json()["renders"]}
        assert set(listed) == {orphaned, kept_render}
        assert (listed[orphaned]["projectId"], listed[orphaned]["projectName"]) == (None, None)
        assert alice.delete(f"/api/renders/{orphaned}").status_code == 204
        usage = alice.get("/api/account/storage").json()
        assert (usage["renderBytes"], [item["id"] for item in usage["renders"]]) == (2, [kept_render])


def test_a_retry_removes_output_left_by_an_attempt_whose_worker_was_killed(tmp_path):
    job_dir = tmp_path / "job"
    (job_dir / "media-1" / "videos").mkdir(parents=True)
    (job_dir / "media-1" / "videos" / "output.mp4").write_bytes(b"partial render")
    (job_dir / "media-notes").mkdir()
    current = job_dir / "media-2"
    current.mkdir()
    RenderManager._remove_earlier_attempts(job_dir, current)
    assert sorted(path.name for path in job_dir.iterdir()) == ["media-2", "media-notes"]
