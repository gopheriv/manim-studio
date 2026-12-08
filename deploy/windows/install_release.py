"""Install a committed Manim Studio release for the personal Windows editor, keeping the workspace and the old release.

    python deploy/windows/install_release.py [--commit HEAD] [--install-dir "%LOCALAPPDATA%\\Manim Studio Local"]

Steps: stop the running editor; back up the workspace with a SHA-256 manifest and SQLite's online backup (and check
it); export the commit with `git archive`; build its Python 3.12 environment (uv, locked) and web bundle (npm ci);
extract the Manim API docs once into manim-api-docs.json so the editor never imports Manim; install
deploy/windows/studio.py; point release.txt and the desktop shortcut at the new release. The previous release folder
and launcher stay in place: to roll back, put the old folder name in release.txt and point the shortcut at its
pythonw.exe again. Needs git, uv and npm on PATH. Never touches renderer.token or the workspace contents.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RELEASE_PATHS = ("apps/web", "services/api", "docs", "examples", "package.json", "package-lock.json")
DATABASE = "manim_studio.db"
RENDERER_ENV_TEMPLATE = """# Your private renderer (docs/private-renderer.md). Restart the editor after changing this file.
# MANIM_STUDIO_RENDERER_URL=http://100.x.y.z:8000
# MANIM_STUDIO_RENDERER_NAME=home-renderer
"""


def run(command: list[str], cwd: Path, **kwargs) -> subprocess.CompletedProcess:
    print(f"> {' '.join(command)}", flush=True)
    return subprocess.run(command, cwd=cwd, check=True, **kwargs)


def long_path(path: Path) -> Path:
    """Render previews nest deeply; the extended-length prefix lifts Windows' 260-character limit."""
    return Path("\\\\?\\" + str(path.resolve())) if os.name == "nt" else path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def back_up_workspace(install: Path) -> Path:
    source = long_path(install / "workspace")
    target = long_path(install / "backups" / f"workspace-{time.strftime('%Y%m%d-%H%M%S')}")
    target.mkdir(parents=True)
    files: dict[str, str] = {}
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source).as_posix()
        if path.is_dir():
            (target / relative).mkdir(parents=True, exist_ok=True)
        elif relative not in {DATABASE, f"{DATABASE}-wal", f"{DATABASE}-shm", f"{DATABASE}-journal"}:
            (target / relative).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target / relative)
            files[relative] = sha256(path)
    plain = lambda path: str(path).removeprefix("\\\\?\\")  # noqa: E731  SQLite rejects extended-length paths.
    source_db = sqlite3.connect(f"file:{plain(source / DATABASE)}?mode=ro", uri=True)
    backup_db = sqlite3.connect(plain(target / DATABASE))
    with backup_db:
        source_db.backup(backup_db)
    source_db.close()
    integrity = backup_db.execute("PRAGMA integrity_check").fetchone()[0]
    tables = [row[0] for row in backup_db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    rows = {name: backup_db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in tables}
    backup_db.close()
    files[DATABASE] = sha256(target / DATABASE)
    mismatched = [relative for relative, digest in files.items() if relative != DATABASE and sha256(target / relative) != digest]
    (target / "BACKUP_MANIFEST.json").write_text(json.dumps(
        {"source": plain(source), "sqlite_integrity": integrity, "table_rows": rows, "files": files}, indent=2),
        encoding="utf-8")
    if integrity != "ok" or mismatched:
        raise RuntimeError(f"The workspace backup did not verify (integrity {integrity}, {len(mismatched)} files differ).")
    print(f"Backed up {len(files)} files ({sum(name.endswith('.mp4') for name in files)} MP4s, "
          f"{rows.get('projects', 0)} projects) to {plain(target)}", flush=True)
    return Path(plain(target))


def stop_editor(install: Path) -> None:
    if (install / "studio.py").is_file() and (install / "launch.key").is_file():
        subprocess.run([sys.executable, str(install / "studio.py"), "stop"], cwd=install, check=False)
    import socket

    for _ in range(60):
        with socket.socket() as probe:
            if probe.connect_ex(("127.0.0.1", 8765)) != 0:
                return
        time.sleep(0.5)
    raise RuntimeError("The editor is still running on port 8765. Close it, then install again.")


def export_release(commit: str, target: Path) -> None:
    archive = target.with_name(f"source-{target.name}.zip")
    run(["git", "archive", "--format=zip", "-o", str(archive), commit, *RELEASE_PATHS], REPO)
    with zipfile.ZipFile(archive) as bundle:
        bundle.extractall(target)


def update_shortcut(pythonw: Path, launcher: Path) -> None:
    script = (
        "$shell = New-Object -ComObject WScript.Shell; "
        "$path = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Manim Studio.lnk'; "
        "$link = $shell.CreateShortcut($path); "
        f"$link.TargetPath = '{pythonw}'; $link.Arguments = '\"{launcher}\" open'; "
        f"$link.WorkingDirectory = '{launcher.parent}'; $link.Save(); Write-Output $path"
    )
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], launcher.parent)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--commit", default="HEAD")
    parser.add_argument("--install-dir", type=Path,
                        default=Path(os.environ.get("LOCALAPPDATA", "")) / "Manim Studio Local")
    parser.add_argument("--skip-backup", action="store_true", help="Only when a verified backup was just made.")
    arguments = parser.parse_args()
    install = arguments.install_dir.resolve()
    commit = run(["git", "rev-parse", "--verify", f"{arguments.commit}^{{commit}}"], REPO,
                 capture_output=True, text=True).stdout.strip()
    target = install / commit[:7]
    if target.exists():
        raise SystemExit(f"{target} already exists. Remove it first to rebuild this release.")
    stop_editor(install)
    if not arguments.skip_backup and (install / "workspace").is_dir():
        back_up_workspace(install)
    export_release(commit, target)
    api, web = target / "services" / "api", target / "apps" / "web"
    run(["uv", "sync", "--frozen", "--no-dev", "--python", "3.12"], api,
        env={**os.environ, "UV_PYTHON_PREFERENCE": "only-managed"})
    run(["npm", "ci", "--no-audit", "--no-fund"], target, shell=os.name == "nt")
    run(["npm", "run", "build"], web, shell=os.name == "nt")
    python = api / ".venv" / "Scripts" / "python.exe"
    run([str(python), "-m", "app.retrieval.docs_loader", "write-cache", str(target / "manim-api-docs.json")], api,
        env={**os.environ, "MANIM_STUDIO_DATA_DIR": str(target / ".docs-cache-data")})
    shutil.rmtree(target / ".docs-cache-data", ignore_errors=True)
    launcher = install / "studio.py"
    previous = (install / "release.txt").read_text(encoding="utf-8").strip() if (install / "release.txt").is_file() else "original"
    if launcher.is_file():
        shutil.copy2(launcher, install / f"studio.{previous}.py")
    shutil.copy2(Path(__file__).with_name("studio.py"), launcher)
    if not (install / "renderer.env").exists():
        (install / "renderer.env").write_text(RENDERER_ENV_TEMPLATE, encoding="utf-8")
    (install / "release.txt").write_text(target.name + "\n", encoding="utf-8")
    update_shortcut(api / ".venv" / "Scripts" / "pythonw.exe", launcher)
    print(f"Installed release {commit} in {target}. Open Manim Studio from the desktop shortcut.")


if __name__ == "__main__":
    main()
