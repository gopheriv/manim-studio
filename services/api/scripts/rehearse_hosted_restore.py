"""Rehearse the hosted upgrade, legacy ownership assignment, backup, restore and rollback on disposable stacks.

Run as root on a Linux Docker host with no other stack on the chosen port:

    python3 services/api/scripts/rehearse_hosted_restore.py --work /srv/m2m/rehearsal \\
        --legacy-source /srv/m2m/src-PREVIOUS --legacy-image manim-studio-render:previous \\
        --api-image manim-studio-render:beta --web-image manim-studio-web:beta

Phases, each recorded as JSON under WORK/evidence (no credentials):
  legacy     start the pre-hosted release on fresh volumes in local mode; create synthetic projects, an asset,
             a template and a verified MP4; then add one legacy JSON project file.
  premigrate back up PostgreSQL and the artifact volume with writers stopped.
  upgrade    start the hosted release on the same volumes so Alembic applies 20261125_0006; confirm accounts
             see nothing, assign the legacy workspace to account a, then check ownership and isolation.
  backup     add hosted-era work for account b, drain, stop writers and back up database and artifacts together.
  downgrade  on the now-disposable migrated copy, check that the schema downgrade keeps legacy rows.
  restore    restore both backups into a clean stack with fresh volumes, reopen every project and verify each
             MP4 against its manifest and the backup inventory. Records the recovery time.
  rollback   restore the pre-migration backup into a clean stack running the previous release.

The restored hosted stack keeps running (WORK/restore-state) for browser checks until `cleanup`.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import secrets
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from hosted_stack import Stack, launch, prepare_stack, run, stop_broker, write_private  # noqa: E402
from verify_compose_rendering import SCENE, wait_for  # noqa: E402
from verify_hosted_recovery import StagingAccount  # noqa: E402

LEGACY_PORT = 8463
MIGRATION = "20261125_0006"
PREVIOUS_REVISION = "20261112_0005"
SCRUBBED = ("MANIM_STUDIO_", "POSTGRES_", "AWS_", "OPENAI_", "COMPOSE_")
INVENTORY = """
import hashlib, json
from pathlib import Path
root = Path('/data')
print(json.dumps({str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(root.rglob('*')) if p.is_file()}))
"""
TABLES = ("accounts", "projects", "project_revisions", "render_jobs", "proposal_runs", "saved_components")


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


class Rehearsal:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.work = Path(args.work).resolve()
        self.evidence = self.work / "evidence"
        self.project = args.project
        self.env = {name: value for name, value in os.environ.items() if not name.startswith(SCRUBBED)}

    def record(self, name: str, data: dict) -> dict:
        self.evidence.mkdir(parents=True, exist_ok=True)
        (self.evidence / f"{name}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"PASS {name}: {json.dumps(data)[:600]}", flush=True)
        return data

    def load(self, name: str) -> dict:
        return json.loads((self.evidence / f"{name}.json").read_text(encoding="utf-8"))

    # Legacy (pre-hosted) release -------------------------------------------------------------------------------

    def legacy_compose(self, project: str, *arguments: str, capture: bool = True, timeout: int = 600) -> str:
        files = ["-f", str(Path(self.args.legacy_source) / "docker-compose.yml"), "-f", str(self.work / "legacy.override.yml")]
        command = ["docker", "compose", "-p", project, "--project-directory", self.args.legacy_source,
                   "--env-file", str(self.work / "legacy.env"), *files, *arguments]
        return run(*command, capture=capture, timeout=timeout, env=self.env)

    def write_legacy_config(self, password: str) -> None:
        image = run("docker", "image", "inspect", "--format", "{{.Id}}", self.args.legacy_image)
        # YAML text because `!override` replaces the base file's published API port.
        override = "services:\n" + "".join(
            f"  {name}:\n    image: \"{image}\"\n    pull_policy: never\n" for name in ("migrate", "render-worker")) + (
            f"  api:\n    image: \"{image}\"\n    pull_policy: never\n    ports: !override\n"
            f"      - \"127.0.0.1:{LEGACY_PORT}:8000\"\n")
        write_private(self.work / "legacy.override.yml", override, mode=0o644)
        write_private(self.work / "legacy.env", f"POSTGRES_PASSWORD={password}\n")

    def legacy_call(self, path: str, data: dict | None = None, *, body: bytes | None = None,
                    content_type: str = "application/json", raw: bool = False):
        payload = body if body is not None else (json.dumps(data).encode() if data is not None else None)
        request = Request(f"http://127.0.0.1:{LEGACY_PORT}{path}", payload, {"Content-Type": content_type})
        with urlopen(request, timeout=60) as response:
            content = response.read()
        return content if raw else json.loads(content)

    def phase_legacy(self) -> dict:
        self.work.mkdir(parents=True, exist_ok=True)
        password = secrets.token_urlsafe(24)
        write_private(self.work / "postgres.password", password)
        self.write_legacy_config(password)
        self.legacy_compose(self.project, "up", "-d", "--no-build", "--wait", "db", "redis", "qdrant", "migrate", "api",
                            "render-worker", capture=False, timeout=900)
        wait_for(lambda: self.legacy_call("/api/health").get("databaseReady"), "Legacy API did not start", 120)
        example = self.legacy_call("/api/examples")[0]
        projects = []
        for name in ("Legacy lesson one", "Legacy lesson two"):
            document = deepcopy(example)
            document.update(id=str(uuid4()), name=name)
            projects.append(self.legacy_call("/api/projects", document))
        first = projects[0]
        asset_bytes = f"legacy synthetic asset {uuid4()}\n".encode()
        boundary = uuid4().hex
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="legacy-note.txt"\r\n'
                f"Content-Type: text/plain\r\n\r\n").encode() + asset_bytes + f"\r\n--{boundary}--\r\n".encode()
        asset = self.legacy_call(f"/api/projects/{first['id']}/assets", body=body,
                                 content_type=f"multipart/form-data; boundary={boundary}")
        template = self.legacy_call("/api/library/components", {
            "name": "Legacy template", "description": "Synthetic pre-hosted template", "tags": ["legacy"],
            "graph": first["graph"], "timeline": first["timeline"]})
        job = self.legacy_call("/api/renders", {**{key: SCENE[key] for key in ("graph", "timeline", "scene")},
                                                "projectId": first["id"], "sceneId": first["activeSceneId"]})

        def finished():
            current = self.legacy_call(f"/api/renders/{job['id']}")
            return current if current["status"] in {"succeeded", "failed", "cancelled"} else None

        job = wait_for(finished, "Legacy render did not finish", 420)
        assert job["status"] == "succeeded", job
        manifest = self.legacy_call(job["manifestUrl"])
        movie = self.legacy_call(job["artifactUrl"], raw=True)
        assert manifest["verification"]["sha256"] == hashlib.sha256(movie).hexdigest()
        self.legacy_compose(self.project, "stop", "api", "render-worker", capture=False)
        # A JSON project left by an older local workspace, imported by the operator's assign-legacy command.
        legacy_json = deepcopy(example)
        legacy_json.update(id=str(uuid4()), name="Legacy JSON lesson")
        run("docker", "run", "--rm", "-i", "--network", "none", "-v", f"{self.project}_studio-data:/data",
            "--user", "10001:10001", "--entrypoint", "sh", self.args.legacy_image, "-c",
            f"mkdir -p /data/projects && cat > /data/projects/{legacy_json['id']}.json", input=json.dumps(legacy_json))
        return self.record("legacy", {
            "legacyImage": self.args.legacy_image,
            "legacyImageId": run("docker", "image", "inspect", "--format", "{{.Id}}", self.args.legacy_image),
            "projects": [project["id"] for project in projects], "jsonProject": legacy_json["id"],
            "asset": {"project": first["id"], "id": asset["id"], "sha256": hashlib.sha256(asset_bytes).hexdigest()},
            "template": template["id"], "render": {"id": job["id"], "project": first["id"],
                                                   "sha256": manifest["verification"]["sha256"]}})

    # Backup and restore ------------------------------------------------------------------------------------------

    def psql(self, project: str, query: str) -> str:
        return run("docker", "exec", f"{project}-db-1", "psql", "-U", "manim", "-d", "manim_studio", "-tA", "-v",
                   "ON_ERROR_STOP=1", "-c", query)

    def table_counts(self, project: str) -> dict:
        present = set(self.psql(project, "SELECT tablename FROM pg_tables WHERE schemaname = 'public';").split())
        return {table: int(self.psql(project, f"SELECT count(*) FROM {table};")) for table in TABLES if table in present}

    def inventory(self, project: str, image: str) -> dict:
        return json.loads(run("docker", "run", "--rm", "--network", "none", "-v", f"{project}_studio-data:/data:ro",
                              "--user", "0", "--entrypoint", "python", image, "-c", INVENTORY, timeout=600))

    def backup(self, project: str, image: str, name: str) -> dict:
        """Back up PostgreSQL and the matching artifact volume while API and workers are stopped."""
        running = [line for line in run("docker", "ps", "--format", "{{.Names}}").splitlines()
                   if line.startswith(f"{project}-") and any(service in line for service in ("-api-", "-render-worker-"))]
        assert not running, f"Stop writers before the backup: {running}"
        active = int(self.psql(project, "SELECT count(*) FROM render_jobs WHERE status IN ('queued', 'running');"))
        assert active == 0, f"{active} renders are still queued or running"
        target = self.work / "backups" / name
        target.mkdir(parents=True, exist_ok=False)
        started = time.monotonic()
        with (target / "postgres.dump").open("wb") as stream:
            subprocess.run(["docker", "exec", f"{project}-db-1", "pg_dump", "-U", "manim", "-d", "manim_studio",
                            "--format=custom", "--no-owner"], stdout=stream, check=True, timeout=600)
        with (target / "artifacts.tar").open("wb") as stream:
            subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{project}_studio-data:/data:ro",
                            "--user", "0", "--entrypoint", "tar", image, "-C", "/data", "--numeric-owner", "-cf", "-",
                            "."], stdout=stream, check=True, timeout=1800)
        inventory = self.inventory(project, image)
        (target / "artifacts.sha256.json").write_text(json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
        manifest = {
            "createdAt": now(), "composeProject": project, "image": run("docker", "image", "inspect", "--format",
                                                                         "{{.Id}}", image),
            "alembicRevision": self.psql(project, "SELECT version_num FROM alembic_version;"),
            "tables": self.table_counts(project), "artifactFiles": len(inventory),
            "files": {name: {"sha256": sha256_file(target / name), "bytes": (target / name).stat().st_size}
                      for name in ("postgres.dump", "artifacts.tar", "artifacts.sha256.json")},
            "excluded": {"redis": "render queue drained before the backup",
                         "qdrant": "derived retrieval index; rebuild with POST /api/ai/reindex"},
            "seconds": round(time.monotonic() - started, 1),
        }
        (target / "backup-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return {"path": str(target), **manifest}

    def restore_volumes(self, backup: Path, project: str, image: str, start_db) -> dict:
        """Load a verified backup into a fresh database and an empty artifact volume."""
        manifest = json.loads((backup / "backup-manifest.json").read_text(encoding="utf-8"))
        for name, expected in manifest["files"].items():
            assert sha256_file(backup / name) == expected["sha256"], f"{name} does not match its backup checksum"
        start_db()
        assert self.table_counts(project) == {}, "The restore target database is not empty"
        assert self.inventory(project, image) == {}, "The restore target artifact volume is not empty"
        with (backup / "postgres.dump").open("rb") as stream:
            subprocess.run(["docker", "exec", "-i", f"{project}-db-1", "pg_restore", "-U", "manim", "-d", "manim_studio",
                            "--no-owner", "--exit-on-error"], stdin=stream, check=True, timeout=600)
        with (backup / "artifacts.tar").open("rb") as stream:
            subprocess.run(["docker", "run", "--rm", "-i", "--network", "none", "-v", f"{project}_studio-data:/data",
                            "--user", "0", "--entrypoint", "tar", image, "-C", "/data", "--numeric-owner", "-xpf", "-"],
                           stdin=stream, check=True, timeout=1800)
        expected_inventory = json.loads((backup / "artifacts.sha256.json").read_text(encoding="utf-8"))
        restored = self.inventory(project, image)
        assert restored == expected_inventory, "Restored artifact files differ from the backup inventory"
        assert self.psql(project, "SELECT version_num FROM alembic_version;") == manifest["alembicRevision"]
        assert self.table_counts(project) == manifest["tables"], "Restored row counts differ from the backup"
        return {"tables": manifest["tables"], "artifactFiles": len(restored), "alembicRevision": manifest["alembicRevision"]}

    # Hosted release on migrated volumes -------------------------------------------------------------------------

    def account(self, stack: Stack, key: str) -> StagingAccount:
        credentials = json.loads((stack.state / "accounts.json").read_text(encoding="utf-8"))["accounts"][key]
        return StagingAccount(stack.origin, credentials["username"], credentials["password"], stack.ssl_context())

    def phase_premigrate(self) -> dict:
        return self.record("premigrate-backup", self.backup(self.project, self.args.legacy_image, "pre-migration"))

    def phase_upgrade(self) -> dict:
        legacy = self.load("legacy")
        self.legacy_compose(self.project, "down", "--remove-orphans", capture=False)
        password = (self.work / "postgres.password").read_text(encoding="utf-8")
        stack = prepare_stack(self.work / "upgrade-state", project=self.project, port=self.args.port,
                              source=Path(self.args.source), api_image=self.args.api_image,
                              web_image=self.args.web_image, postgres_password=password)
        launch(stack, ["a", "b"])
        revision = self.psql(self.project, "SELECT version_num FROM alembic_version;")
        assert revision == MIGRATION, revision
        owners = self.psql(self.project, "SELECT count(*) FROM projects WHERE owner_id IS NOT NULL;")
        assert owners == "0", "Migration assigned owners without an operator decision"
        a, b = self.account(stack, "a"), self.account(stack, "b")
        legacy_urls = [f"/api/projects/{project}" for project in legacy["projects"]] + [
            f"/api/renders/{legacy['render']['id']}/artifacts", f"/api/library/components/{legacy['template']}"]
        for account in (a, b):
            assert account.get("/api/projects") == [], "An account saw unassigned legacy projects"
            assert all(account.call(url)[0] == 404 for url in legacy_urls), "Unassigned legacy data was reachable"

        def assign(key: str) -> dict:
            username = json.loads((stack.state / "accounts.json").read_text())["accounts"][key]["username"]
            output = stack.compose("exec", "-T", "api", "python", "-m", "app.manage_accounts", "assign-legacy", username,
                                   input=f"{username}\n", timeout=120)
            return ast.literal_eval(output[output.index("{"):])

        assigned = assign("a")
        expected = {"projects": 3, "saved_components": 1, "render_jobs": 1, "project_revisions": 0, "proposal_runs": 0}
        assert assigned == expected, assigned
        visible = sorted(project["id"] for project in a.get("/api/projects"))
        assert visible == sorted([*legacy["projects"], legacy["jsonProject"]]), visible
        status, _, movie = a.call(f"/api/renders/{legacy['render']['id']}/artifacts")
        assert status == 200 and hashlib.sha256(movie).hexdigest() == legacy["render"]["sha256"]
        manifest = a.get(f"/api/renders/{legacy['render']['id']}/manifest")
        assert manifest["verification"]["sha256"] == legacy["render"]["sha256"]
        status, _, asset = a.call(f"/api/projects/{legacy['asset']['project']}/assets/{legacy['asset']['id']}")
        assert status == 200 and hashlib.sha256(asset).hexdigest() == legacy["asset"]["sha256"]
        assert a.call(f"/api/library/components/{legacy['template']}")[0] == 200
        assert b.get("/api/projects") == [] and all(b.call(url)[0] == 404 for url in legacy_urls)
        second = assign("b")
        assert set(second.values()) == {0}, f"A second assignment moved records: {second}"
        return self.record("upgrade", {
            "alembicRevision": revision, "apiImageId": stack.meta["apiImageId"], "webImageId": stack.meta["webImageId"],
            "assignedToA": assigned, "secondAssignmentToB": second, "legacyMp4Sha256": legacy["render"]["sha256"],
            "visibleToA": len(visible), "visibleToB": 0})

    def phase_backup(self) -> dict:
        stack = Stack(self.work / "upgrade-state")
        a, b = self.account(stack, "a"), self.account(stack, "b")
        # Hosted-era work by the second account, so the backup holds both ownership paths.
        document = b.get("/api/examples")[0]
        document.update(id=str(uuid4()), name="Hosted-era lesson")
        status, _, body = b.call("/api/projects", document)
        assert status == 201, (status, body[:300])
        project = json.loads(body)
        status, _, body = b.call("/api/renders", {**{key: SCENE[key] for key in ("graph", "timeline", "scene")},
                                                  "projectId": project["id"], "sceneId": project["activeSceneId"]},
                                 key=uuid4().hex)
        assert status == 202, (status, body[:300])
        job_id = json.loads(body)["id"]
        wait_for(lambda: b.get(f"/api/renders/{job_id}")["status"] in {"succeeded", "failed"}, "Hosted render", 420)
        snapshot = {key: self.snapshot(account) for key, account in (("a", a), ("b", b))}
        assert any(render["sha256"] for render in snapshot["b"]["renders"]), "The hosted-era render did not publish"
        (self.work / "snapshot.json").write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
        stack.compose("stop", "web", "api", "render-worker", capture=False)
        backup = self.backup(self.project, self.args.api_image, "hosted")
        return self.record("backup", {**backup, "snapshot": {key: {"projects": len(value["projects"]),
                                                                    "renders": len(value["renders"])}
                                                              for key, value in snapshot.items()}})

    @staticmethod
    def snapshot(account: StagingAccount) -> dict:
        projects, renders = [], []
        for project in account.get("/api/projects"):
            projects.append({"id": project["id"], "name": project["name"], "updatedAt": project["updatedAt"]})
            for job in account.get(f"/api/projects/{project['id']}/renders"):
                digest = None
                if job["status"] == "succeeded":
                    digest = account.get(job["manifestUrl"])["verification"]["sha256"]
                renders.append({"id": job["id"], "project": project["id"], "status": job["status"], "sha256": digest})
        return {"projects": sorted(projects, key=lambda item: item["id"]), "renders": sorted(renders, key=lambda item: item["id"])}

    def phase_downgrade(self) -> dict:
        """Exercise the schema downgrade on the disposable migrated copy after its backup."""
        stack = Stack(self.work / "upgrade-state")
        before = self.table_counts(self.project)
        stack.compose("run", "--rm", "--no-deps", "migrate", "python", "-m", "alembic", "downgrade", PREVIOUS_REVISION,
                      capture=False, timeout=300)
        revision = self.psql(self.project, "SELECT version_num FROM alembic_version;")
        after = self.table_counts(self.project)
        owner_columns = self.psql(self.project, "SELECT count(*) FROM information_schema.columns "
                                                "WHERE table_schema = 'public' AND column_name = 'owner_id';")
        assert revision == PREVIOUS_REVISION and "accounts" not in after and owner_columns == "0", (revision, after)
        assert all(after[table] == before[table] for table in after), (before, after)
        stack.compose("down", "--remove-orphans", capture=False, check=False)
        stop_broker(stack)
        return self.record("downgrade", {"from": MIGRATION, "to": revision, "rowsBefore": before, "rowsAfter": after})

    def phase_restore(self) -> dict:
        backup = self.work / "backups" / "hosted"
        snapshot = json.loads((self.work / "snapshot.json").read_text(encoding="utf-8"))
        project = f"{self.project}-restored"
        started = time.monotonic()
        stack = prepare_stack(self.work / "restore-state", project=project, port=self.args.port,
                              source=Path(self.args.source), api_image=self.args.api_image,
                              web_image=self.args.web_image)

        def start_db() -> None:
            stack.compose("create", "--no-build", capture=False)
            stack.compose("up", "-d", "--no-build", "--wait", "db", capture=False)

        loaded = self.restore_volumes(backup, project, self.args.api_image, start_db)
        restored_at = time.monotonic()
        # The restored database already holds the accounts; reuse their operator credentials.
        accounts = json.loads((self.work / "upgrade-state" / "accounts.json").read_text(encoding="utf-8"))
        accounts["origin"] = stack.origin
        write_private(stack.state / "accounts.json", json.dumps(accounts, indent=2) + "\n")
        launch(stack, [])
        first_verified = None
        verified = []
        for key in ("a", "b"):
            account = self.account(stack, key)
            current = self.snapshot(account)
            assert current == snapshot[key], f"Account {key} differs after restore"
            for project_entry in current["projects"]:
                assert account.get(f"/api/projects/{project_entry['id']}")["name"] == project_entry["name"]
                assert account.get(f"/api/projects/{project_entry['id']}/scenes")
            for render in current["renders"]:
                if render["sha256"] is None:
                    continue
                status, _, movie = account.call(f"/api/renders/{render['id']}/artifacts")
                assert status == 200 and hashlib.sha256(movie).hexdigest() == render["sha256"], render
                # Decode the downloaded bytes inside the release image; the host needs no FFmpeg.
                probe = subprocess.run(["docker", "exec", "-i", f"{project}-api-1", "ffprobe", "-v", "error",
                                        "-show_entries", "format=duration", "-of", "json", "-i", "pipe:0"],
                                       input=movie, capture_output=True, check=True, timeout=120)
                verified.append({"account": key, "render": render["id"], "project": render["project"],
                                 "sha256": render["sha256"],
                                 "durationSeconds": float(json.loads(probe.stdout)["format"]["duration"])})
                first_verified = first_verified or round(time.monotonic() - started, 1)
        other = self.account(stack, "b")
        for project_entry in snapshot["a"]["projects"]:
            assert other.call(f"/api/projects/{project_entry['id']}")[0] == 404, "Isolation changed after restore"
        total = round(time.monotonic() - started, 1)
        evidence = {"composeProject": project, "origin": stack.origin, "apiImageId": stack.meta["apiImageId"],
                    "webImageId": stack.meta["webImageId"], **loaded, "verifiedMp4s": verified,
                    "secondsToDataLoaded": round(restored_at - started, 1), "secondsToFirstVerifiedMp4": first_verified,
                    "secondsToAllVerified": total,
                    "projects": {key: [entry["id"] for entry in value["projects"]] for key, value in snapshot.items()}}
        return self.record("restore", evidence)

    def phase_rollback(self) -> dict:
        """The documented rollback: the pre-migration backup on a clean stack with the previous release."""
        legacy = self.load("legacy")
        project = f"{self.project}-rollback"
        started = time.monotonic()

        def start_db() -> None:
            self.legacy_compose(project, "create", "--no-build", "db", "redis", "qdrant", "migrate", "api",
                                "render-worker", capture=False)
            self.legacy_compose(project, "up", "-d", "--no-build", "--wait", "db", capture=False)

        loaded = self.restore_volumes(self.work / "backups" / "pre-migration", project, self.args.legacy_image, start_db)
        self.legacy_compose(project, "up", "-d", "--no-build", "--wait", "redis", "qdrant", "migrate", "api",
                            "render-worker", capture=False, timeout=900)
        wait_for(lambda: self.legacy_call("/api/health").get("databaseReady"), "Rolled-back API did not start", 120)
        listed = {project_entry["id"] for project_entry in self.legacy_call("/api/projects")}
        assert set(legacy["projects"]) <= listed, listed
        movie = self.legacy_call(f"/api/renders/{legacy['render']['id']}/artifacts", raw=True)
        assert hashlib.sha256(movie).hexdigest() == legacy["render"]["sha256"]
        self.legacy_compose(project, "down", "--volumes", "--remove-orphans", capture=False)
        return self.record("rollback", {**loaded, "projectsListed": len(listed), "legacyMp4Sha256": legacy["render"]["sha256"],
                                        "seconds": round(time.monotonic() - started, 1)})

    def cleanup(self) -> None:
        for state in ("upgrade-state", "restore-state"):
            path = self.work / state
            if (path / "stack.json").exists():
                stack = Stack(path)
                stack.compose("down", "--volumes", "--remove-orphans", capture=False, check=False)
                stop_broker(stack)
        for project in (self.project, f"{self.project}-rollback"):
            run("docker", "compose", "-p", project, "down", "--volumes", "--remove-orphans", check=False, env=self.env)


PHASES = ("legacy", "premigrate", "upgrade", "backup", "downgrade", "restore", "rollback")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--work", required=True, help="private working directory for backups, state and evidence")
    parser.add_argument("--legacy-source", help="checkout of the previous release (its Compose file is used)")
    parser.add_argument("--legacy-image", help="Dockerfile.api image of the previous release")
    parser.add_argument("--api-image", help="release Dockerfile.api image")
    parser.add_argument("--web-image", help="release Dockerfile.web image")
    parser.add_argument("--source", default=str(Path(__file__).resolve().parents[3]), help="release checkout")
    parser.add_argument("--project", default="m2m-rehearsal")
    parser.add_argument("--port", type=int, default=8453)
    parser.add_argument("--phases", default=",".join(PHASES), help=f"comma-separated subset of {', '.join(PHASES)}")
    parser.add_argument("--cleanup", action="store_true", help="remove every rehearsal stack and its volumes, then exit")
    args = parser.parse_args()
    rehearsal = Rehearsal(args)
    if args.cleanup:
        rehearsal.cleanup()
        return
    phases = [phase for phase in args.phases.split(",") if phase]
    unknown = set(phases) - set(PHASES)
    if unknown or not all((args.legacy_source, args.legacy_image, args.api_image, args.web_image)):
        parser.error(f"Give --legacy-source, --legacy-image, --api-image and --web-image; unknown phases: {unknown}")
    for phase in phases:
        try:
            getattr(rehearsal, f"phase_{phase}")()
        except BaseException as error:
            rehearsal.evidence.mkdir(parents=True, exist_ok=True)
            (rehearsal.evidence / f"{phase}.failed.json").write_text(json.dumps({"phase": phase, "error": repr(error)[:2000],
                                                                                 "at": now()}, indent=2), encoding="utf-8")
            print(f"FAIL {phase}: {error!r}", flush=True)
            raise


if __name__ == "__main__":
    main()
