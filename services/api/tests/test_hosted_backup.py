import hashlib
import io
import json
import os
import tarfile

import pytest

from scripts.backup_hosted import (
    BACKUP_FILES,
    archive_inventory,
    count_copy_rows,
    find_backup,
    read_env_file,
    sha256_file,
    verify_backup,
    write_status,
)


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


def test_row_counts_come_from_the_dump_script_itself():
    script = [b"SET statement_timeout = 0;\n",
              b"COPY public.projects (id, document) FROM stdin;\n", b"p1\t{}\n", b"p2\t{\"a\": \"x\\ny\"}\n", b"\\.\n",
              b"COPY public.render_jobs (id) FROM stdin;\n", b"\\.\n",
              b"COPY public.alembic_version (version_num) FROM stdin;\n", b"20261205_0007\n", b"\\.\n"]
    assert count_copy_rows(script) == {"projects": 2, "render_jobs": 0}


def test_the_inventory_comes_from_the_archive_itself(tmp_path):
    archive = tmp_path / "artifacts.tar"
    with tarfile.open(archive, "w") as tar:
        for name, data in (("./renders/a/output.mp4", b"movie"), ("./projects/p/assets/x/note.txt", b"note")):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            tar.addfile(entry, io.BytesIO(data))
        directory = tarfile.TarInfo("./renders")
        directory.type = tarfile.DIRTYPE
        tar.addfile(directory)  # Directories are not files and stay out of the inventory.
    assert archive_inventory(archive) == {"projects/p/assets/x/note.txt": hashlib.sha256(b"note").hexdigest(),
                                          "renders/a/output.mp4": hashlib.sha256(b"movie").hexdigest()}
