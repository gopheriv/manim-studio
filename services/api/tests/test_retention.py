"""The retention sweep keeps downloadable work and bounds everything else; --dry-run removes nothing."""
import os
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from app import api_support
from app.account_context import account_id
from app.db import session_scope
from app.manage_accounts import create_account
from app.models import (
    AccountTokenRecord,
    BrowserSessionRecord,
    ProjectRecord,
    ProposalRunRecord,
    RenderJobRecord,
)
from app.rendering import RenderManager
from app.retention import sweep
from app.storage import data_root

NOW = datetime.now(UTC)
OLD = NOW - timedelta(days=45)


@pytest.fixture
def stack(monkeypatch, tmp_path):
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "hosted")
    monkeypatch.setenv("MANIM_STUDIO_PUBLIC_ORIGIN", "https://studio.example.test")
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("app.retention.tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    (tmp_path / "tmp").mkdir()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(api_support, "render_manager", RenderManager(queue_mode="local"))
    return create_account("alice", "alice password 123"), tmp_path


def aged(path, days=2):
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))
    return path


def render(owner, status, updated, mp4=False):
    job_id = str(uuid4())
    folder = api_support.render_manager._job_dir(job_id)
    folder.mkdir(parents=True)
    (folder / "render.log").write_text("log")
    if mp4:
        (folder / "output.mp4").write_bytes(b"mp4")
    token = account_id.set(owner)
    try:
        with session_scope() as session:
            session.add(RenderJobRecord(id=job_id, project_id=None, status=status, quality="preview", created_at=updated,
                                        updated_at=updated, request_data={}, cancel_requested=False, logs_path=str(folder / "render.log"),
                                        artifact_path=str(folder / "output.mp4") if mp4 else None))
    finally:
        account_id.reset(token)
    return job_id, folder


def test_sweep_keeps_downloadable_work_and_removes_what_is_stale(stack):
    alice, tmp_path = stack
    root = data_root()
    old_failed = render(alice, "failed", OLD)
    recent_failed = render(alice, "failed", NOW - timedelta(days=2))
    old_mp4 = render(alice, "succeeded", OLD, mp4=True)
    orphan_render = root / "renders" / str(uuid4())
    orphan_render.mkdir(parents=True)
    aged(orphan_render)
    young_orphan = root / "renders" / str(uuid4())
    young_orphan.mkdir()

    project_id, kept_asset, lost_asset = str(uuid4()), str(uuid4()), str(uuid4())
    for asset in (kept_asset, lost_asset):
        (root / "projects" / project_id / "assets" / asset).mkdir(parents=True)
        aged(root / "projects" / project_id / "assets" / asset)
    gone_project_asset = root / "projects" / str(uuid4()) / "assets" / str(uuid4())
    gone_project_asset.mkdir(parents=True)
    aged(gone_project_asset)
    token = account_id.set(alice)
    try:
        with session_scope() as session:
            session.add(ProjectRecord(id=project_id, name="Kept", schema_version="1.0.0", created_at=NOW, updated_at=NOW,
                                      document={"id": project_id, "assets": [{"id": kept_asset}]}))
            past_retention = NOW - timedelta(days=100)  # Finished AI runs are kept for 90 days.
            session.add(ProposalRunRecord(id=str(uuid4()), status="rejected", created_at=past_retention,
                                          updated_at=past_retention, expires_at=past_retention, context={"prompt": "old prompt"}))
            session.add(ProposalRunRecord(id=str(uuid4()), status="proposing", created_at=OLD, updated_at=OLD,
                                          expires_at=NOW + timedelta(minutes=5), context={"prompt": "still running"}))
    finally:
        account_id.reset(token)
    with session_scope() as session:
        session.add(BrowserSessionRecord(token_hash="e" * 64, account_id=alice, expires_at=NOW - timedelta(minutes=1)))
        session.add(BrowserSessionRecord(token_hash="f" * 64, account_id=alice, expires_at=NOW + timedelta(hours=1)))
        session.add(AccountTokenRecord(token_hash="a" * 64, account_id=alice, purpose="invite", created_at=OLD,
                                       expires_at=OLD + timedelta(days=7), used_at=None))
    export = root / "exports" / "stale.zip"
    export.parent.mkdir(parents=True)
    export.write_bytes(b"zip")
    aged(export, days=1)
    upload_left = tmp_path / "tmp" / "manim-studio-asset-abc.png"
    upload_left.write_bytes(b"partial")
    aged(upload_left)
    deleted_account_preview = root / "previews" / str(uuid4())
    deleted_account_preview.mkdir(parents=True)
    deleted_account_video = root / "visuals" / str(uuid4())
    deleted_account_video.mkdir(parents=True)
    own_preview = root / "previews" / alice
    own_preview.mkdir()

    preview = sweep(dry_run=True)
    assert preview["failedRenders"] == 1 and preview["orphanRenderFolders"] == 1 and preview["orphanUploads"] == 2
    assert old_failed[1].exists() and export.exists() and orphan_render.exists()  # A dry run removes nothing.

    counts = sweep()
    assert counts == preview
    assert not old_failed[1].exists() and recent_failed[1].exists()
    assert (old_mp4[1] / "output.mp4").is_file()  # Downloadable work stays until its owner deletes it.
    assert not orphan_render.exists() and young_orphan.exists()
    assert (root / "projects" / project_id / "assets" / kept_asset).exists()
    assert not (root / "projects" / project_id / "assets" / lost_asset).exists()
    assert not gone_project_asset.parent.parent.exists()  # Empty folders of a deleted project go too.
    assert not export.exists() and not upload_left.exists()
    assert not deleted_account_preview.exists() and not deleted_account_video.exists() and own_preview.exists()
    assert (counts["expiredSessions"], counts["oldLinks"], counts["finishedAiRuns"]) == (1, 1, 1)
    with session_scope() as session:
        assert session.get(RenderJobRecord, old_failed[0]) is None and session.get(RenderJobRecord, old_mp4[0]) is not None
        assert session.get(BrowserSessionRecord, "f" * 64) is not None
        assert [run.status for run in session.query(ProposalRunRecord)] == ["proposing"]
    assert set(sweep().values()) == {0}  # Running it again finds nothing.
