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


class FakeDocker:
    """Synthetic Docker state; none of these tests start a daemon or use existing containers."""

    names = {"web-id": "test-web-1", "api-id": "test-api-1", "worker-id": "test-render-worker-1",
             "other-id": "other-web-1"}

    def __init__(self):
        self.running = set(self.names)
        self.changes = []
        self.on_stop = None
        self.on_start = None
        self.health_checks = 0
        self.on_health = lambda: "healthy"

    def run(self, docker, command, *arguments, timeout=600):
        assert docker == "docker" and timeout > 0
        if command == "ps":
            assert arguments == ("--no-trunc", "--format", "{{.Names}}\t{{.ID}}")
            return "\n".join(f"{name}\t{key}" for key, name in self.names.items() if key in self.running)
        if command == "inspect":
            assert arguments == ("--type", "container", "--format",
                                 "{{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}", "api-id")
            assert "api-id" in self.running and "web-id" not in self.running
            self.health_checks += 1
            return self.on_health()
        self.changes.append((command, *arguments))
        assert arguments and all(self.names[key].startswith("test-") for key in arguments)
        if command == "stop":
            if self.on_stop:
                self.on_stop(arguments)
            self.running.difference_update(arguments)
        elif command == "start":
            assert not self.running.intersection(arguments)
            if self.on_start:
                self.on_start(arguments)
            self.running.update(arguments)
        else:
            pytest.fail(f"Unexpected Docker operation {command}")
        return ""


@pytest.fixture
def fake_maintenance(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from scripts import backup_hosted

    args = SimpleNamespace(compose_project="test", image="fixture-image", staging=tmp_path / "plaintext",
                           quiesce=True, drain_seconds=100, status_file=tmp_path / "status.json")
    fake = FakeDocker()
    stores = []

    def create(_project, _image, stage, *, require_stopped):
        assert not require_stopped or fake.running == {"other-id"}
        stage.mkdir(parents=True)
        (stage / "postgres.dump").write_bytes(b"synthetic")
        return {"image": "fixture-image", "alembicRevision": "fixture-revision",
                "artifactFiles": 1, "tables": {"projects": 1}, "consistency": "stopped" if require_stopped else "online"}

    def store(_settings, _stage, _project):
        assert fake.running >= {"web-id", "api-id"}
        stores.append("stored")
        return {"snapshot": "fixture-snapshot"}

    monkeypatch.setattr(backup_hosted, "run", fake.run)
    monkeypatch.setattr(backup_hosted, "psql", lambda *_: "0")
    monkeypatch.setattr(backup_hosted, "create_backup", create)
    monkeypatch.setattr(backup_hosted, "store", store)
    yield backup_hosted, args, fake, stores
    assert not list(args.staging.glob("*"))  # Even failure paths remove the unencrypted copy.


def test_backup_starts_the_backend_before_ingress_and_before_restic(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id", "worker-id"),
                              ("start", "api-id", "worker-id"), ("start", "web-id")]
    assert stores == ["stored"]
    status = json.loads(args.status_file.read_text())
    assert status["snapshot"] == "fixture-snapshot" and status["lastError"] is None


def test_database_drain_failure_restores_only_ingress(fake_maintenance, monkeypatch):
    module, args, docker, stores = fake_maintenance
    docker.running.remove("worker-id")  # Deliberately stopped before the backup.
    def unavailable(*_):
        raise OSError("PostgreSQL check unavailable")
    monkeypatch.setattr(module, "psql", unavailable)
    with pytest.raises(OSError, match="PostgreSQL check unavailable"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("start", "web-id")]
    assert docker.running == {"web-id", "api-id", "other-id"} and not stores
    assert "PostgreSQL check unavailable" in json.loads(args.status_file.read_text())["lastError"]


def test_failed_ingress_stop_is_reconciled_even_after_docker_changes_state(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    def stop_then_lose_reply(targets):
        docker.running.difference_update(targets)
        raise TimeoutError("Docker stop response lost")
    docker.on_stop = stop_then_lose_reply
    with pytest.raises(TimeoutError, match="response lost"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("start", "web-id")]
    assert docker.running == set(docker.names) and not stores


def test_partial_worker_stop_does_not_restart_the_already_running_worker(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    def fail_after_stopping_api(targets):
        if "api-id" in targets:
            docker.running.remove("api-id")
            raise OSError("The batch stop was interrupted")
    docker.on_stop = fail_after_stopping_api
    with pytest.raises(OSError, match="batch stop was interrupted"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id", "worker-id"),
                              ("start", "api-id"), ("start", "web-id")]
    assert docker.running == set(docker.names) and not stores


def test_partial_restart_retries_only_containers_still_stopped(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    def fail_once_after_starting_api(targets):
        if "api-id" in targets:
            docker.running.add("api-id")
            raise OSError("The batch start was interrupted")
    docker.on_start = fail_once_after_starting_api
    with pytest.raises(OSError, match="batch start was interrupted"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id", "worker-id"),
                              ("start", "api-id", "worker-id"), ("start", "worker-id"), ("start", "web-id")]
    assert docker.running == set(docker.names) and not stores


def test_unrecoverable_restart_records_the_problem_and_leaves_ingress_closed(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    def always_fail(_targets):
        raise OSError("Docker cannot start the backend")
    docker.on_start = always_fail
    with pytest.raises(OSError, match="cannot start") as error:
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id", "worker-id"),
                              ("start", "api-id", "worker-id"), ("start", "api-id", "worker-id")]
    assert docker.running == {"other-id"} and not stores
    assert error.value.__notes__
    status = json.loads(args.status_file.read_text())
    assert "Service restart incomplete" in status["lastError"] and status.get("snapshot") is None


def test_online_backup_does_not_stop_or_restart_any_services(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    args.quiesce = False
    module.backup_command(args, {})
    assert not docker.changes and stores == ["stored"]




def test_changed_writer_during_drain_aborts_without_touching_replacement(fake_maintenance, monkeypatch):
    module, args, docker, stores = fake_maintenance
    docker.names = dict(docker.names, **{"replacement-id": "test-api-1"})
    def api_rollout(*_):
        docker.running.remove("api-id")
        docker.running.add("replacement-id")
        return "0"
    monkeypatch.setattr(module, "psql", api_rollout)
    with pytest.raises(RuntimeError, match="writers changed"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id")]
    assert docker.running == {"replacement-id", "worker-id", "other-id"} and not stores


def test_failed_archive_cleans_plaintext_and_restores_the_previous_state(fake_maintenance, monkeypatch):
    module, args, docker, stores = fake_maintenance
    docker.running.remove("worker-id")
    def partial_archive(_project, _image, stage, *, require_stopped):
        assert require_stopped and docker.running == {"other-id"}
        stage.mkdir(parents=True)
        (stage / "partial.dump").write_bytes(b"unverified fixture")
        raise OSError("Archive did not finish")
    monkeypatch.setattr(module, "create_backup", partial_archive)
    with pytest.raises(OSError, match="Archive did not finish"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id"), ("start", "api-id"), ("start", "web-id")]
    assert docker.running == {"web-id", "api-id", "other-id"} and not stores




@pytest.mark.parametrize("gone", ["api-id", "worker-id"])
def test_a_writer_disappearing_during_drain_is_never_restarted_or_hidden(fake_maintenance, monkeypatch, gone):
    module, args, docker, stores = fake_maintenance

    def disappears(*_):
        docker.running.remove(gone)
        return "0"

    monkeypatch.setattr(module, "psql", disappears)
    with pytest.raises(RuntimeError, match="writers changed"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id")]
    assert gone not in docker.running and docker.health_checks == 0 and not stores
    status = json.loads(args.status_file.read_text())
    assert "original Compose backend" in status["lastError"]


def test_ingress_stays_closed_until_compose_says_the_restarted_api_is_ready(fake_maintenance, monkeypatch):
    from types import SimpleNamespace

    module, args, docker, stores = fake_maintenance
    observed = iter(["starting", "unhealthy", "healthy"])
    docker.on_health = lambda: next(observed)
    delays = []
    monkeypatch.setattr(module, "time", SimpleNamespace(strftime=module.time.strftime, gmtime=module.time.gmtime,
                                                       monotonic=lambda: 0, sleep=delays.append))
    module.backup_command(args, {})
    assert docker.health_checks == 3 and delays == [2, 2]
    assert docker.changes[-2:] == [("start", "api-id", "worker-id"), ("start", "web-id")]
    assert stores == ["stored"]


@pytest.mark.parametrize(("health", "detail"), [("unhealthy", "did not become healthy"),
                                                 ("missing", "healthcheck is unavailable")])
def test_unready_api_blocks_ingress_even_when_docker_lists_it_running(fake_maintenance, monkeypatch, health, detail):
    module, args, docker, stores = fake_maintenance
    docker.on_health = lambda: health
    monkeypatch.setattr(module, "API_READINESS_TIMEOUT", 0)
    with pytest.raises(RuntimeError, match=detail):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id", "worker-id"), ("start", "api-id", "worker-id")]
    assert docker.running == {"api-id", "worker-id", "other-id"} and docker.health_checks == 2 and not stores
    assert detail in json.loads(args.status_file.read_text())["lastError"]


def test_healthcheck_success_is_not_enough_if_the_worker_disappears(fake_maintenance):
    module, args, docker, stores = fake_maintenance

    def loses_worker():
        docker.running.remove("worker-id")
        return "healthy"

    docker.on_health = loses_worker
    with pytest.raises(RuntimeError, match="original Compose backend"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "api-id", "worker-id"), ("start", "api-id", "worker-id")]
    assert docker.running == {"api-id", "other-id"} and docker.health_checks == 1 and not stores


def test_preexisting_stopped_api_is_not_started_as_a_side_effect(fake_maintenance):
    module, args, docker, stores = fake_maintenance
    docker.running.remove("api-id")
    with pytest.raises(RuntimeError, match="API was not running before backup"):
        module.backup_command(args, {})
    assert docker.changes == [("stop", "web-id"), ("stop", "worker-id"), ("start", "worker-id")]
    assert docker.running == {"worker-id", "other-id"} and docker.health_checks == 0 and not stores
