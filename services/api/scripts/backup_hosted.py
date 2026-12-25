"""Encrypted, off-host backups of a hosted stack: its PostgreSQL database and artifact store, together.

    python3 backup_hosted.py init    --env-file /etc/manim-studio/backup.env
    python3 backup_hosted.py backup  --env-file /etc/manim-studio/backup.env [--quiesce]
    python3 backup_hosted.py restore --env-file /etc/manim-studio/backup.env --to DIR [--snapshot latest]
    python3 backup_hosted.py load    --backup DIR --compose-project PROJECT --image API_IMAGE

The env file is root-only (mode 0600). It holds the restic settings (RESTIC_REPOSITORY, RESTIC_PASSWORD_FILE and
the repository's own credentials) and MANIM_STUDIO_BACKUP_PROJECT and MANIM_STUDIO_BACKUP_IMAGE. restic encrypts
on this host, so the off-host repository never sees plaintext. Nothing here prints those values.

A backup is a custom-format pg_dump without owners or privileges, a tar of the artifact volume with numeric
owners, a per-file SHA-256 inventory and a manifest. rehearse_hosted_restore.py restores exactly this layout.
Online backups dump the database first and then archive the artifacts, so every MP4 the dump references exists
unless someone deleted it in between. Use --quiesce to stop the API and workers for a fully consistent copy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path

INVENTORY = """
import hashlib, json
from pathlib import Path
root = Path('/data')
print(json.dumps({str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(root.rglob('*')) if p.is_file()}))
"""
TABLES = ("accounts", "projects", "project_revisions", "render_jobs", "proposal_runs", "saved_components")
WRITERS = ("web", "api", "render-worker")
RETENTION = ("--keep-daily", "7", "--keep-weekly", "4", "--keep-monthly", "6")
BACKUP_FILES = ("postgres.dump", "artifacts.tar", "artifacts.sha256.json")
TAG = "manim-studio"
API_READINESS_TIMEOUT = 60


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run(*command: str, timeout: int = 600, **kwargs) -> str:
    return subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, timeout=timeout, **kwargs).stdout.strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


# PostgreSQL and the artifact volume -------------------------------------------------------------------------------

def psql(project: str, query: str) -> str:
    return run("docker", "exec", f"{project}-db-1", "psql", "-U", "manim", "-d", "manim_studio", "-tA", "-v",
               "ON_ERROR_STOP=1", "-c", query)


def table_counts(project: str) -> dict[str, int]:
    present = set(psql(project, "SELECT tablename FROM pg_tables WHERE schemaname = 'public';").split())
    return {table: int(psql(project, f"SELECT count(*) FROM {table};")) for table in TABLES if table in present}


def inventory(project: str, image: str) -> dict[str, str]:
    return json.loads(run("docker", "run", "--rm", "--network", "none", "-v", f"{project}_studio-data:/data:ro",
                          "--user", "0", "--entrypoint", "python", image, "-c", INVENTORY, timeout=1800))


def running_writer_ids(project: str) -> dict[str, str]:
    names = {f"{project}-{service}-1" for service in WRITERS}
    rows = run("docker", "ps", "--no-trunc", "--format", "{{.Names}}\t{{.ID}}", timeout=10).splitlines()
    return {name: container_id for row in rows for name, _, container_id in [row.partition("\t")]
            if name in names and container_id}


def running_writers(project: str) -> list[str]:
    return list(running_writer_ids(project))


def count_copy_rows(lines) -> dict[str, int]:
    """Rows per table in a pg_restore --data-only script: one line per row between COPY and \\."""
    counts: dict[str, int] = {}
    table = None
    for line in lines:
        if table is None:
            if line.startswith(b"COPY public."):
                name = line[len(b"COPY public."):].split(b" ", 1)[0].decode()
                table = name if name in TABLES else ""
                if table:
                    counts[table] = 0
        elif line == b"\\.\n":
            table = None
        elif table:
            counts[table] += 1
    return counts


def dump_row_counts(project: str, dump: Path) -> dict[str, int]:
    """Count each table's rows in the dump itself, so the manifest describes exactly what was dumped."""
    with dump.open("rb") as stream, subprocess.Popen(
            ["docker", "exec", "-i", f"{project}-db-1", "pg_restore", "--data-only", "-f", "-"],
            stdin=stream, stdout=subprocess.PIPE) as process:
        assert process.stdout is not None
        counts = count_copy_rows(process.stdout)
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, "pg_restore --data-only")
    return counts


def archive_inventory(archive: Path) -> dict[str, str]:
    """SHA-256 of every file in the archive itself, so the inventory describes exactly what was archived."""
    files = {}
    with tarfile.open(archive, mode="r|") as members:
        for member in members:
            if member.isfile():
                stream = members.extractfile(member)
                assert stream is not None
                digest = hashlib.sha256()
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                files[member.name.removeprefix("./")] = digest.hexdigest()
    return dict(sorted(files.items()))


def create_backup(project: str, image: str, target: Path, *, require_stopped: bool) -> dict:
    """Write postgres.dump, artifacts.tar, artifacts.sha256.json and backup-manifest.json into an empty target."""
    if require_stopped:
        running = running_writers(project)
        assert not running, f"Stop writers before the backup: {running}"
        active = int(psql(project, "SELECT count(*) FROM render_jobs WHERE status IN ('queued', 'running');"))
        assert active == 0, f"{active} renders are still queued or running"
    target.mkdir(parents=True, exist_ok=False)
    os.chmod(target, 0o700)
    started = time.monotonic()
    with (target / "postgres.dump").open("wb") as stream:
        # No owners or grants: the restore target provisions its own roles when migrate runs.
        subprocess.run(["docker", "exec", f"{project}-db-1", "pg_dump", "-U", "manim", "-d", "manim_studio",
                        "--format=custom", "--no-owner", "--no-privileges"], stdout=stream, check=True, timeout=1800)
    with (target / "artifacts.tar").open("wb") as stream:
        subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{project}_studio-data:/data:ro",
                        "--user", "0", "--entrypoint", "tar", image, "-C", "/data", "--numeric-owner", "-cf", "-", "."],
                       stdout=stream, check=True, timeout=3600)
    # Counts and inventory come from the dump and the archive, not the live system: a save while the backup runs
    # can then never yield a backup whose own checks disagree with what a restore loads.
    files = archive_inventory(target / "artifacts.tar")
    (target / "artifacts.sha256.json").write_text(json.dumps(files, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "createdAt": now(), "composeProject": project, "consistency": "stopped" if require_stopped else "online",
        "image": run("docker", "image", "inspect", "--format", "{{.Id}}", image),
        "alembicRevision": psql(project, "SELECT version_num FROM alembic_version;"),
        "tables": dump_row_counts(project, target / "postgres.dump"), "artifactFiles": len(files),
        "files": {name: {"sha256": sha256_file(target / name), "bytes": (target / name).stat().st_size}
                  for name in BACKUP_FILES},
        "excluded": {"redis": "the render queue; drain it before a planned restore",
                     "qdrant": "derived retrieval index; rebuild with POST /api/ai/reindex"},
        "seconds": round(time.monotonic() - started, 1),
    }
    (target / "backup-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def verify_backup(backup: Path) -> dict:
    """Check every backup file against the manifest's SHA-256 sums and return the manifest."""
    manifest = json.loads((backup / "backup-manifest.json").read_text(encoding="utf-8"))
    for name in BACKUP_FILES:
        expected = manifest["files"][name]["sha256"]
        if sha256_file(backup / name) != expected:
            raise ValueError(f"{name} does not match its backup checksum")
    return manifest


def load_backup(backup: Path, project: str, image: str) -> dict:
    """Load a verified backup into a running, empty database and an empty artifact volume."""
    manifest = verify_backup(backup)
    assert table_counts(project) == {}, "The restore target database is not empty"
    assert inventory(project, image) == {}, "The restore target artifact volume is not empty"
    with (backup / "postgres.dump").open("rb") as stream:
        subprocess.run(["docker", "exec", "-i", f"{project}-db-1", "pg_restore", "-U", "manim", "-d", "manim_studio",
                        "--no-owner", "--no-privileges", "--exit-on-error"], stdin=stream, check=True, timeout=1800)
    with (backup / "artifacts.tar").open("rb") as stream:
        subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "-v", f"{project}_studio-data:/data",
                        "--user", "0", "--entrypoint", "tar", image, "-C", "/data", "--numeric-owner", "-xpf", "-"],
                       stdin=stream, check=True, timeout=3600)
    expected = json.loads((backup / "artifacts.sha256.json").read_text(encoding="utf-8"))
    assert inventory(project, image) == expected, "Restored artifact files differ from the backup inventory"
    assert psql(project, "SELECT version_num FROM alembic_version;") == manifest["alembicRevision"]
    assert table_counts(project) == manifest["tables"], "Restored row counts differ from the backup"
    return {"tables": manifest["tables"], "artifactFiles": len(expected), "alembicRevision": manifest["alembicRevision"]}


# restic -----------------------------------------------------------------------------------------------------------

def read_env_file(path: Path) -> dict[str, str]:
    """KEY=VALUE lines from a root-only file; comments and blank lines are ignored."""
    if os.name == "posix" and path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"{path} must not be readable by group or others (use mode 0600).")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            key, separator, value = line.partition("=")
            if not separator or not key.strip().isidentifier():
                raise ValueError(f"{path}: expected KEY=VALUE lines")
            values[key.strip()] = value.strip()
    missing = [key for key in ("RESTIC_REPOSITORY",) if not values.get(key)]
    if not (values.get("RESTIC_PASSWORD_FILE") or values.get("RESTIC_PASSWORD_COMMAND")):
        missing.append("RESTIC_PASSWORD_FILE")
    if missing:
        raise ValueError(f"{path} does not set {', '.join(missing)}")
    return values


def restic(settings: dict[str, str], *arguments: str, timeout: int = 7200, cwd: Path | None = None) -> str:
    # restic reads its repository settings and credentials from the environment, never from arguments.
    environment = {name: value for name, value in os.environ.items() if not name.startswith(("RESTIC_", "AWS_", "B2_"))}
    environment.update(settings)
    return run("restic", *arguments, timeout=timeout, env=environment, cwd=cwd)


def store(settings: dict[str, str], backup: Path, project: str) -> dict:
    """Upload one verified backup directory as a restic snapshot, then apply the retention policy."""
    verify_backup(backup)
    output = restic(settings, "backup", "--json", "--tag", TAG, "--tag", project, "--host", socket.gethostname(), ".",
                    cwd=backup)
    summary = next(json.loads(line) for line in reversed(output.splitlines())
                   if line.startswith("{") and json.loads(line).get("message_type") == "summary")
    restic(settings, "forget", "--tag", TAG, "--group-by", "host,tags", *RETENTION, "--prune")
    return {"snapshot": summary["snapshot_id"], "bytesAdded": summary.get("data_added"),
            "bytesProcessed": summary.get("total_bytes_processed")}


def fetch(settings: dict[str, str], destination: Path, snapshot: str = "latest") -> Path:
    """Restore a snapshot into an empty directory and return the verified backup directory inside it."""
    destination.mkdir(parents=True, exist_ok=False)
    os.chmod(destination, 0o700)
    restic(settings, "restore", snapshot, "--tag", TAG, "--target", str(destination))
    backup = find_backup(destination)
    verify_backup(backup)
    return backup


def find_backup(root: Path) -> Path:
    """restic restores absolute source paths below the target; find the single backup directory."""
    manifests = sorted(root.rglob("backup-manifest.json"))
    if len(manifests) != 1:
        raise ValueError(f"Expected one backup in {root}, found {len(manifests)}")
    return manifests[0].parent


def write_status(path: Path, update: dict) -> None:
    """A small JSON file for the host monitor: the last success survives later failures."""
    status = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    status.update(update)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")


class BackupMaintenance:
    """Track the previously running containers this attempt may have stopped."""

    def __init__(self, project: str) -> None:
        self.project = project
        self.web = f"{project}-web-1"
        self.api = f"{project}-api-1"
        self.original_backend: dict[str, str] = {}
        self.pending: dict[str, str] = {}

    def stop(self, targets: dict[str, str], *, timeout: int) -> None:
        if targets:
            # A failed or interrupted multi-container stop can already have stopped some
            # containers. Record the exact running IDs *before* requesting any changes.
            self.pending.update(targets)
            run("docker", "stop", *targets.values(), timeout=timeout)

    def quiesce(self, drain_seconds: int) -> None:
        """Close ingress, drain renders, then stop API and worker writes."""
        before = running_writer_ids(self.project)
        self.original_backend = {name: container_id for name, container_id in before.items() if name != self.web}
        if self.web in before:
            self.stop({self.web: before[self.web]}, timeout=120)
        deadline = time.monotonic() + drain_seconds
        while (active := int(psql(self.project, "SELECT count(*) FROM render_jobs WHERE status IN ('queued', 'running');"))):
            if time.monotonic() > deadline:
                raise RuntimeError(f"{active} renders were still queued or running after {drain_seconds} s; backup skipped.")
            time.sleep(5)
        current = running_writer_ids(self.project)
        if current != self.original_backend:
            raise RuntimeError("The Compose writers changed during the backup drain; backup skipped.")
        self.stop(current, timeout=300)

    def _retain_stopped(self) -> None:
        running = running_writer_ids(self.project)
        if any(name in running and running[name] != container_id for name, container_id in self.pending.items()):
            raise RuntimeError("A backup-stopped container was replaced during maintenance.")
        self.pending = {name: container_id for name, container_id in self.pending.items()
                        if running.get(name) != container_id}

    def _check_backend(self) -> None:
        current = {name: container_id for name, container_id in running_writer_ids(self.project).items() if name != self.web}
        if current != self.original_backend:
            raise RuntimeError("Cannot reopen ingress: the original Compose backend is not running.")

    def _wait_for_api(self) -> None:
        api = self.original_backend.get(self.api)
        if api is None:
            raise RuntimeError("Cannot reopen ingress: the API was not running before backup.")
        deadline = time.monotonic() + API_READINESS_TIMEOUT
        while True:
            self._check_backend()
            # Use Compose's local /api/ready healthcheck, not a public-URL probe. Never
            # interpret an absent healthcheck, a replaced container, or mere "running" as ready.
            health = run("docker", "inspect", "--type", "container", "--format",
                         "{{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}", api, timeout=10)
            if health == "healthy":
                self._check_backend()
                return
            if health not in {"starting", "unhealthy"}:
                raise RuntimeError("Cannot reopen ingress: the API's Compose healthcheck is unavailable.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"Cannot reopen ingress: the API did not become healthy in {API_READINESS_TIMEOUT}s.")
            time.sleep(min(2, remaining))

    def resume(self) -> None:
        if not self.pending:
            return
        self._retain_stopped()
        # Bring back the backend before opening ingress. If a command is interrupted after
        # Docker changes state, the next call rechecks it rather than starting a replacement
        # container with the same name or touching a service that was down before backup.
        backend = [container_id for name, container_id in self.pending.items() if name != self.web]
        if backend:
            run("docker", "start", *backend, timeout=300)
            self._retain_stopped()
            if any(name != self.web for name in self.pending):
                raise RuntimeError("A backup-stopped backend container did not stay running.")
        if self.web in self.pending:
            self._wait_for_api()
            run("docker", "start", self.pending[self.web], timeout=300)
            self._retain_stopped()
            if self.web in self.pending:
                raise RuntimeError("The backup-stopped ingress container did not stay running.")


def backup_command(args: argparse.Namespace, settings: dict[str, str]) -> None:
    project = args.compose_project or settings.get("MANIM_STUDIO_BACKUP_PROJECT")
    image = args.image or settings.get("MANIM_STUDIO_BACKUP_IMAGE")
    if not project or not image:
        sys.exit("Set MANIM_STUDIO_BACKUP_PROJECT and MANIM_STUDIO_BACKUP_IMAGE in the env file or pass them.")
    staging = Path(args.staging) / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    maintenance = BackupMaintenance(project)
    failure: BaseException | None = None
    recovery_error: BaseException | None = None
    try:
        if args.quiesce:
            maintenance.quiesce(args.drain_seconds)
        manifest = create_backup(project, image, staging, require_stopped=args.quiesce)
        maintenance.resume()
        stored = store(settings, staging, project)
        result = {"lastSuccessAt": now(), "composeProject": project, "image": manifest["image"],
                  "alembicRevision": manifest["alembicRevision"],
                  "artifactFiles": manifest["artifactFiles"], "tables": manifest["tables"],
                  "consistency": manifest["consistency"], **stored}
        write_status(Path(args.status_file), {**result, "lastError": None})
        print(json.dumps(result, indent=2))
    except BaseException as error:
        failure = error
        raise
    finally:
        try:
            # Retry interrupted/partial restarts and unwind failures anywhere in quiesce,
            # including before its drain or stop returns. It is a no-op for online backups.
            maintenance.resume()
        except BaseException as error:
            recovery_error = error
            if failure is None:
                raise
            failure.add_note(f"Could not restore the backup-stopped services: {error!r}")
        finally:
            # The staging copy is unencrypted; only the restic snapshot may outlive the run.
            shutil.rmtree(staging, ignore_errors=True)
            if error := failure or recovery_error:
                detail = repr(error)
                if recovery_error is not None and recovery_error is not error:
                    detail = f"Service restart incomplete: {recovery_error!r}; backup error: {detail}"
                write_status(Path(args.status_file), {"lastFailureAt": now(), "lastError": detail[:500]})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "backup", "restore", "check"):
        command = commands.add_parser(name)
        command.add_argument("--env-file", type=Path, required=True)
    backup = commands.choices["backup"]
    backup.add_argument("--compose-project")
    backup.add_argument("--image", help="the stack's Dockerfile.api image, used for archive tools")
    backup.add_argument("--quiesce", action="store_true",
                        help="maintenance window: stop web, drain renders, stop the API and workers, back up, restart")
    backup.add_argument("--drain-seconds", type=int, default=900,
                        help="how long --quiesce waits for queued and running renders to finish")
    backup.add_argument("--staging", default="/var/backups/manim-studio")
    backup.add_argument("--status-file", default="/var/lib/manim-studio/backup-status.json")
    restore = commands.choices["restore"]
    restore.add_argument("--to", type=Path, required=True, help="an empty directory for the verified backup")
    restore.add_argument("--snapshot", default="latest")
    load = commands.add_parser("load", help="load a restored backup into a clean stack whose db is running")
    load.add_argument("--backup", type=Path, required=True)
    load.add_argument("--compose-project", required=True)
    load.add_argument("--image", required=True)
    args = parser.parse_args()
    if args.command == "load":
        print(json.dumps(load_backup(find_backup(args.backup), args.compose_project, args.image), indent=2))
        return
    settings = read_env_file(args.env_file)
    if args.command == "init":
        restic(settings, "init")
    elif args.command == "check":
        restic(settings, "check", "--read-data-subset", "5%")
    elif args.command == "restore":
        print(fetch(settings, args.to, args.snapshot))
    else:
        backup_command(args, settings)


if __name__ == "__main__":
    main()
