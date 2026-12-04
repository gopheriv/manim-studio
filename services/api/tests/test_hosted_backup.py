import json
import os

import pytest

from scripts.backup_hosted import BACKUP_FILES, find_backup, read_env_file, sha256_file, verify_backup, write_status


def make_backup(directory):
    directory.mkdir(parents=True)
    files = {}
    for name in BACKUP_FILES:
        (directory / name).write_bytes(f"synthetic {name}".encode())
        files[name] = {"sha256": sha256_file(directory / name), "bytes": (directory / name).stat().st_size}
    (directory / "backup-manifest.json").write_text(json.dumps({"files": files, "alembicRevision": "20261125_0006"}))
    return directory


def test_verified_backup_rejects_a_changed_file(tmp_path):
    backup = make_backup(tmp_path / "backup")
    assert verify_backup(backup)["alembicRevision"] == "20261125_0006"
    (backup / "artifacts.tar").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="artifacts.tar"):
        verify_backup(backup)


def test_a_restic_restore_is_found_below_its_absolute_source_path(tmp_path):
    backup = make_backup(tmp_path / "restored" / "var" / "backups" / "manim-studio" / "20261204T030000Z")
    assert find_backup(tmp_path / "restored") == backup
    make_backup(tmp_path / "restored" / "other")
    with pytest.raises(ValueError, match="found 2"):
        find_backup(tmp_path / "restored")


def test_env_file_needs_a_repository_and_a_password_source_and_must_be_private(tmp_path):
    path = tmp_path / "backup.env"
    path.write_text("# restic settings\nRESTIC_REPOSITORY=s3:https://backup.example/manim\nRESTIC_PASSWORD_FILE=/etc/pw\n\n")
    os.chmod(path, 0o600)
    assert read_env_file(path) == {"RESTIC_REPOSITORY": "s3:https://backup.example/manim", "RESTIC_PASSWORD_FILE": "/etc/pw"}
    path.write_text("RESTIC_REPOSITORY=/srv/repo\n")
    with pytest.raises(ValueError, match="RESTIC_PASSWORD_FILE"):
        read_env_file(path)
    path.write_text("not a setting\n")
    with pytest.raises(ValueError, match="KEY=VALUE"):
        read_env_file(path)
    if os.name == "posix":
        path.write_text("RESTIC_REPOSITORY=/srv/repo\nRESTIC_PASSWORD_FILE=/etc/pw\n")
        os.chmod(path, 0o644)
        with pytest.raises(PermissionError):
            read_env_file(path)


def test_status_keeps_the_last_success_after_a_failure(tmp_path):
    status = tmp_path / "state" / "backup-status.json"
    write_status(status, {"lastSuccessAt": "2026-12-04T03:30:00Z", "snapshot": "abc123", "lastError": None})
    write_status(status, {"lastFailureAt": "2026-12-05T03:30:00Z", "lastError": "RuntimeError('repository unreachable')"})
    recorded = json.loads(status.read_text())
    assert recorded["lastSuccessAt"] == "2026-12-04T03:30:00Z" and recorded["snapshot"] == "abc123"
    assert recorded["lastError"].startswith("RuntimeError")
