"""Verify DOMPurify provenance/version against the npm lock AND the shipped JS.

The text-only Python viewer needs no sanitizer. Absence is allowed only in a real
build with no runtime DOMPurify dependency and no recognizable sanitizer code.
If a consumer returns, an npm override alone is not proof of what was bundled.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = re.compile(r"\d+\.\d+\.\d+")
# DOMPurify assigns its version alongside its removed list; works across chunks.
SIGNATURE = re.compile(r"""\.version\s*=\s*["'`]([^"'`]+)["'`]\s*[,;]\s*[\w$]+\.removed\s*=\s*\[\s*\]""")
MONACO = re.compile(r"MonacoEnvironment|(?:^|[/\\])monaco-editor(?:[/\\]|$)|vs/editor/editor\.main")
MONACO_ASSET = re.compile(r"monaco|^editor\.worker[-.]", re.I)


def verify(assets: Path, lock: dict, expected: str) -> str:
    if not VERSION.fullmatch(expected):
        raise ValueError("DOMPurify policy must specify an exact, stable version.")
    packages = lock.get("packages", {})
    if lock.get("lockfileVersion") != 3 or not {"", "apps/web"} <= packages.keys():
        raise ValueError("Expected the repository npm workspace lockfile.")

    locked = runtime = False
    for path, package in packages.items():
        names = {path.rsplit("node_modules/", 1)[-1], package.get("name", "")}
        if any(name == "monaco-editor" or name.startswith("@monaco-editor/") for name in names):
            raise ValueError("Monaco reintroduced; review its vendored browser sanitizer before shipping.")
        if "dompurify" in names:
            locked = True
            runtime |= not package.get("dev", False)
            if package.get("version") != expected:
                raise ValueError(f"Unpinned DOMPurify in npm lock: {path} (expected {expected}).")

    scripts = sorted(assets.rglob("*.js"))
    if not any(p.name.startswith("index-") and p.stat().st_size for p in scripts):
        raise ValueError("Missing built Vite entry JS; refusing to pass an empty or incorrect assets directory.")

    shipped = 0
    for path in scripts:
        text = path.read_text(encoding="utf-8")
        if MONACO_ASSET.search(path.name) or MONACO.search(text):
            raise ValueError(f"Unexpected Monaco runtime or worker in {path.name}.")
        versions = SIGNATURE.findall(text)
        if not versions and "dompurify" in (path.name + text).lower():
            raise ValueError(f"Unrecognized DOMPurify code in {path.name}; inspect its version signature.")
        for version in versions:
            if not locked or version != expected:
                raise ValueError(f"Unexpected bundled DOMPurify {version} in {path.name}; require locked {expected}.")
        shipped += len(versions)
    if runtime and not shipped:
        raise ValueError("Runtime DOMPurify is locked but no copy was verified in the bundle.")
    if shipped:
        return f"Verified {shipped} bundled DOMPurify copy/copies, all pinned to {expected}."
    return f"Verified {len(scripts)} JavaScript assets: no runtime DOMPurify or Monaco; exact pin {expected} retained."


def main() -> int:
    if len(sys.argv) not in (2, 3):
        print("Usage: check_web_dompurify.py ASSETS_DIR [EXPECTED_VERSION]", file=sys.stderr)
        return 2
    try:
        expected = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))["overrides"]["dompurify"]
        if len(sys.argv) == 3 and sys.argv[2] != expected:
            raise ValueError("Requested DOMPurify version differs from the repository pin.")
        lock = json.loads((ROOT / "package-lock.json").read_text(encoding="utf-8"))
        print(verify(Path(sys.argv[1]), lock, expected))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f"Web bundle check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
