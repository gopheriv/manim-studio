"""Invites, recovery, session revocation, data export and deletion for the invite-only beta."""
import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app import api_support
from app.account_context import account_id
from app.account_lifecycle import delete_account, invite, issue_reset
from app.db import session_scope
from app.hosted_controls import route_class
from app.main import app
from app.manage_accounts import create_account
from app.models import (
    AccountRecord,
    AccountTokenRecord,
    BrowserSessionRecord,
    ProjectRecord,
    ProposalRunRecord,
    RenderJobRecord,
    SavedComponentRecord,
)
from app.rendering import RenderManager

ORIGIN = "https://studio.example.test"
PASSWORD = "test account password"
NEW_PASSWORD = "a brand new password"


@pytest.fixture
def hosted(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", ORIGIN)
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MANIM_STUDIO_SELF_SIGNUP", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    manager = RenderManager(queue_mode="local")
    monkeypatch.setattr(manager, "_submit_local", lambda _job_id: None)
    monkeypatch.setattr(api_support, "render_manager", manager)
    # The in-process login limiter is shared by every test in this process; its behaviour has its own tests.
    monkeypatch.setattr("app.hosted_controls._SlidingWindow.admit", lambda _self, _name, _client: None)
    return create_account("alice", PASSWORD), create_account("bob", PASSWORD)


def client() -> TestClient:
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


def sign_in(test_client: TestClient, username: str, password: str = PASSWORD):
    response = test_client.post("/api/session/login", json={"username": username, "password": password})
    if response.status_code == 200:
        test_client.headers["X-CSRF-Token"] = response.json()["csrfToken"]
    return response


def adopt(test_client: TestClient, response) -> None:
    assert response.status_code == 200, response.text
    test_client.headers["X-CSRF-Token"] = response.json()["csrfToken"]


def signed_in(test_client: TestClient) -> bool:
    return test_client.get("/api/projects").status_code == 200


def test_an_invite_link_sets_the_password_once_and_signs_in(hosted):
    _, token = invite("carol")
    with client() as carol, client() as other:
        assert sign_in(carol, "carol").status_code == 401  # Nobody can sign in before the invite is used.
        assert carol.post("/api/session/redeem", json={"token": token, "password": "short"}).status_code == 422
        adopt(carol, carol.post("/api/session/redeem", json={"token": token, "password": NEW_PASSWORD}))
        assert carol.get("/api/session").json()["account"]["username"] == "carol"
        assert signed_in(carol)
        reused = other.post("/api/session/redeem", json={"token": token, "password": "someone else's password"})
        assert reused.status_code == 400 and "already used" in reused.json()["detail"]
        assert sign_in(other, "carol", NEW_PASSWORD).status_code == 200
    with session_scope() as session:  # Only the hash is stored.
        assert session.scalar(select(func.count()).where(AccountTokenRecord.token_hash == token)) == 0


def test_links_expire_are_replaced_and_refuse_disabled_accounts(hosted):
    alice_id, _ = hosted
    first = issue_reset("alice")
    second = issue_reset("alice")
    with client() as anonymous:
        assert anonymous.post("/api/session/redeem", json={"token": first, "password": NEW_PASSWORD}).status_code == 400
        with session_scope() as session:
            session.execute(update(AccountTokenRecord).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        assert anonymous.post("/api/session/redeem", json={"token": second, "password": NEW_PASSWORD}).status_code == 400
        third = issue_reset("alice")
        with session_scope() as session:
            session.get(AccountRecord, alice_id).disabled = True
        assert anonymous.post("/api/session/redeem", json={"token": third, "password": NEW_PASSWORD}).status_code == 400
        assert anonymous.post("/api/session/redeem", json={"token": "x" * 43, "password": NEW_PASSWORD}).status_code == 400
    with pytest.raises(ValueError, match="Enable the account"):
        issue_reset("alice")


def test_a_reset_link_signs_out_every_existing_session(hosted):
    with client() as laptop, client() as phone, client() as recovery:
        assert sign_in(laptop, "alice").status_code == 200 and sign_in(phone, "alice").status_code == 200
        adopt(recovery, recovery.post("/api/session/redeem", json={"token": issue_reset("alice"), "password": NEW_PASSWORD}))
        assert not signed_in(laptop) and not signed_in(phone) and signed_in(recovery)
        assert sign_in(laptop, "alice", PASSWORD).status_code == 401
        assert sign_in(laptop, "alice", NEW_PASSWORD).status_code == 200


def test_changing_the_password_keeps_this_session_and_signs_out_the_others(hosted):
    with client() as laptop, client() as phone:
        sign_in(laptop, "alice")
        sign_in(phone, "alice")
        wrong = laptop.post("/api/account/password", json={"currentPassword": "not it at all", "newPassword": NEW_PASSWORD})
        assert wrong.status_code == 403
        assert laptop.post("/api/account/password", json={"currentPassword": PASSWORD, "newPassword": "short"}).status_code == 422
        assert laptop.post("/api/account/password", json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD}).status_code == 204
        assert signed_in(laptop) and not signed_in(phone)
        assert sign_in(phone, "alice", NEW_PASSWORD).status_code == 200


def test_sign_out_everywhere_and_operator_revocation(hosted):
    alice_id, _ = hosted
    from app.account_lifecycle import revoke_sessions

    with client() as laptop, client() as phone, client() as bob:
        sign_in(laptop, "alice")
        sign_in(phone, "alice")
        sign_in(bob, "bob")
        assert laptop.post("/api/session/logout-everywhere").status_code == 204
        assert not signed_in(laptop) and not signed_in(phone) and signed_in(bob)
        sign_in(laptop, "alice")
        assert revoke_sessions(alice_id) == 1
        assert not signed_in(laptop) and signed_in(bob)


def finished_render(owner: str, project_id: str | None, payload: bytes) -> str:
    job_id = str(uuid4())
    job_dir = api_support.render_manager._job_dir(job_id)
    job_dir.mkdir(parents=True)
    (job_dir / "output.mp4").write_bytes(payload)
    (job_dir / "render.log").write_text("Render completed.\n")
    now = datetime.now(UTC)
    token = account_id.set(owner)
    try:
        with session_scope() as session:
            session.add(RenderJobRecord(
                id=job_id, project_id=project_id, status="succeeded", quality="preview", created_at=now, updated_at=now,
                request_data={"sceneName": "Main", "manifest": {"verification": {"sizeBytes": len(payload)}}},
                cancel_requested=False, artifact_path=str(job_dir / "output.mp4"), logs_path=str(job_dir / "render.log"),
            ))
            session.add(ProposalRunRecord(id=str(uuid4()), status="created", created_at=now, updated_at=now,
                                          expires_at=now + timedelta(minutes=5), context={"mode": "generate", "prompt": "a circle"}))
    finally:
        account_id.reset(token)
    return job_id


def make_work(test_client: TestClient, owner: str, name: str) -> dict:
    project = test_client.get("/api/examples").json()[0]
    project.update(id=str(uuid4()), name=name)
    project = test_client.post("/api/projects", json=project).json()
    upload = test_client.post(f"/api/projects/{project['id']}/assets", files={"file": ("notes.txt", f"{name} notes".encode(), "text/plain")})
    assert upload.status_code == 201, upload.text
    template = test_client.post("/api/library/components", json={"name": f"{name} template", "description": "Reusable", "tags": [],
                                                                 "graph": project["graph"], "timeline": project["timeline"]})
    assert template.status_code == 201, template.text
    job = finished_render(owner, project["id"], f"{name} mp4".encode())
    return {"project": project, "asset": upload.json(), "template": template.json(), "job": job}


def test_export_contains_all_of_my_work_and_none_of_anyone_elses(hosted):
    alice_id, bob_id = hosted
    with client() as alice, client() as bob:
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        mine = make_work(alice, alice_id, "Alice")
        theirs = make_work(bob, bob_id, "Bob")
        response = alice.get("/api/account/export")
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "application/zip"
        assert "manim-studio-alice-" in response.headers["content-disposition"]
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = set(archive.namelist())
        project_dir = f"projects/{mine['project']['id']}"
        assert json.loads(archive.read("account.json"))["username"] == "alice"
        assert json.loads(archive.read(f"{project_dir}/project.json"))["name"] == "Alice"
        assert archive.read(f"{project_dir}/assets/{mine['asset']['id']}-notes.txt") == b"Alice notes"
        assert archive.read(f"renders/{mine['job']}/output.mp4") == b"Alice mp4"
        assert f"renders/{mine['job']}/render.log" in names
        assert json.loads(archive.read(f"templates/{mine['template']['id']}.json"))["name"] == "Alice template"
        assert any(name.startswith("ai-runs/") for name in names)
        assert not any(theirs["project"]["id"] in name or theirs["job"] in name or theirs["template"]["id"] in name for name in names)
        assert b"Bob" not in b"".join(archive.read(name) for name in names)
    assert not list((api_support.render_manager.root.parent / "exports").glob("*.zip"))  # Removed after sending.


def test_deleting_my_account_removes_everything_and_leaves_others_intact(hosted):
    alice_id, bob_id = hosted
    with client() as alice, client() as bob, client() as again:
        sign_in(alice, "alice")
        sign_in(bob, "bob")
        mine = make_work(alice, alice_id, "Alice")
        theirs = make_work(bob, bob_id, "Bob")
        previews = api_support.render_manager.root.parent / "previews"
        for owner in (alice_id, bob_id):  # Cached native previews of each account's scenes.
            (previews / owner / ("0" * 64)).mkdir(parents=True)
            (previews / owner / ("0" * 64) / "output.mp4").write_bytes(b"preview")
        assert alice.post("/api/account/delete", json={"password": PASSWORD, "confirmUsername": "bob"}).status_code == 422
        assert alice.post("/api/account/delete", json={"password": "wrong password!!", "confirmUsername": "alice"}).status_code == 403
        assert alice.post("/api/account/delete", json={"password": PASSWORD, "confirmUsername": "Alice"}).status_code == 204
        assert not signed_in(alice) and sign_in(again, "alice").status_code == 401
        assert not api_support.render_manager._job_dir(mine["job"]).exists()
        assert not (previews / alice_id).exists() and (previews / bob_id / ("0" * 64) / "output.mp4").is_file()
        assert bob.get(f"/api/projects/{theirs['project']['id']}").status_code == 200
        assert bob.get(f"/api/renders/{theirs['job']}/artifacts").content == b"Bob mp4"
    with session_scope() as session:
        assert session.get(AccountRecord, alice_id) is None
        for model in (ProjectRecord, RenderJobRecord, SavedComponentRecord, ProposalRunRecord):
            assert session.scalar(select(func.count()).select_from(model).where(model.owner_id == alice_id)) == 0
            assert session.scalar(select(func.count()).select_from(model).where(model.owner_id == bob_id)) >= 1
        assert session.scalar(select(func.count()).select_from(BrowserSessionRecord).where(BrowserSessionRecord.account_id == alice_id)) == 0
    assert delete_account(alice_id) is False  # Retrying is harmless.


def test_self_signup_is_off_by_default_and_works_only_when_enabled(hosted, monkeypatch):
    with client() as anonymous, client() as signed:
        assert anonymous.post("/api/session/signup", json={"username": "dave", "password": NEW_PASSWORD}).status_code == 401
        sign_in(signed, "alice")
        assert signed.post("/api/session/signup", json={"username": "dave", "password": NEW_PASSWORD}).status_code == 404
        assert anonymous.get("/api/session").json()["signupEnabled"] is False
    monkeypatch.setenv("MANIM_STUDIO_SELF_SIGNUP", "true")
    with client() as anonymous:
        assert anonymous.get("/api/session").json()["signupEnabled"] is True
        adopt(anonymous, anonymous.post("/api/session/signup", json={"username": "dave", "password": NEW_PASSWORD}))
        assert signed_in(anonymous)
        assert anonymous.post("/api/session/signup", json={"username": "dave", "password": NEW_PASSWORD}).status_code == 409


def test_link_and_signup_routes_share_the_login_rate_limit_and_need_the_exact_origin(hosted):
    for path in ("/api/session/login", "/api/session/redeem", "/api/session/signup"):
        assert route_class("POST", path) == "login"
    with TestClient(app, base_url=ORIGIN, headers={"Origin": "https://elsewhere.test"}) as foreign:
        assert foreign.post("/api/session/redeem", json={"token": issue_reset("alice"), "password": NEW_PASSWORD}).status_code == 403
