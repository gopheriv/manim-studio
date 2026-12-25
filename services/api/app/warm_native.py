"""Typed, single-job bootstrap for a local, already-imported ManimCE interpreter.

Runs as a standalone child of render_supervisor. No scene is imported before dispatch, and a
used interpreter is never returned to the pool (native capture installs process-global hooks).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

APP = Path(__file__).resolve().parent
MAX_MESSAGE = 32_768
ADMIT = "P"
READY = "manim-standby-ready-v1"


def config_override(directory: Path) -> bool:
    # Manim 0.21 checks the home path; the artifact fingerprint also tracks the configurable
    # APPDATA/XDG path. Reject either so preimport never activates a plugin or masks a changed config.
    home = Path.home()
    if os.name == "nt":
        actual = home / "AppData/Roaming/Manim/manim.cfg"
        recorded = Path(os.environ.get("APPDATA", str(home))) / "Manim/manim.cfg"
    else:
        actual = home / ".config/manim/manim.cfg"
        recorded = Path(os.environ.get("XDG_CONFIG_HOME", str(home / ".config"))) / "manim/manim.cfg"
    return any(os.path.lexists(path) for path in (actual, recorded, directory / "manim.cfg"))


@dataclass(frozen=True)
class WarmJob:
    directory: str
    media: str
    source_hash: str
    quality: Literal["-ql", "-qh"]
    capture: Literal["plain", "export", "sections"]
    labels: bool
    disable_cache: bool

    def __post_init__(self) -> None:
        if not (isinstance(self.directory, str) and Path(self.directory).is_absolute()
                and isinstance(self.media, str) and re.fullmatch(r"media(?:-[a-zA-Z0-9]+)?", self.media)
                and isinstance(self.source_hash, str) and re.fullmatch(r"[a-f0-9]{64}", self.source_hash)
                and self.quality in ("-ql", "-qh") and self.capture in ("plain", "export", "sections")
                and type(self.labels) is bool and type(self.disable_cache) is bool):
            raise ValueError("Invalid native worker job.")
        # With the animation cache on, the capture replays the labels of an animation it does not draw again.
        if self.labels and self.capture != "export":
            raise ValueError("Invalid native label capture job.")
        if self.capture == "sections" and (self.quality != "-ql" or not self.disable_cache):
            raise ValueError("Sections are only available for preview.")

    def wire(self) -> bytes:
        return (json.dumps(asdict(self)) + "\n").encode("ascii")

    @classmethod
    def decode(cls, wire: bytes) -> WarmJob:
        if len(wire) > MAX_MESSAGE or not wire.endswith(b"\n"):
            raise ValueError("Invalid native worker message.")
        return cls(**json.loads(wire))

    def command(self, source: Path) -> list[str]:
        media = Path(self.directory) / self.media
        args = [self.quality, "--silent", "--renderer", "cairo", "--format", "mp4", "--media_dir", str(media)]
        if self.disable_cache:
            args += ["--disable_caching"]
        args += [str(source), "GeneratedScene"]
        if self.capture == "plain":
            return [sys.executable, "-m", "manim", *args]
        marker = "preview-sections-encoding.started" if self.capture == "sections" else "encoding.started"
        return [sys.executable, str(APP / "native_label_capture.py"), str(media / marker),
                str(media / "label-plan.json") if self.labels else "", *args]

    @classmethod
    def for_command(cls, directory: Path, media: Path, command: list[str], source_hash: str, kind: str) -> WarmJob | None:
        # Do not accept arbitrary commands/options or filenames. Unsupported engine changes take the cold path.
        if not directory.is_absolute() or media.parent != directory or not media.name or not command:
            return None
        capture = ("plain" if command[1:3] == ["-m", "manim"]
                   else "sections" if len(command) > 2 and Path(command[2]).name == "preview-sections-encoding.started" else "export")
        if capture == "sections" and kind != "preview" or kind == "preview" and str(media / "label-plan.json") in command:
            return None
        if kind == "render" and capture != "export":
            return None
        try:
            job = cls(str(directory), media.name, source_hash, "-qh" if "-qh" in command else "-ql",
                      capture, str(media / "label-plan.json") in command, "--disable_caching" in command)
        except ValueError:
            return None
        return job if job.command(directory / "scene.py") == command and len(job.wire()) <= MAX_MESSAGE else None


def main() -> int:
    # Only the readiness token uses stdout. Neither library banners nor native job logs go to the control pipe.
    signal_fd = os.dup(sys.stdout.fileno())
    with open(os.devnull, "wb", buffering=0) as sink:
        os.dup2(sink.fileno(), 1)
        os.dup2(sink.fileno(), 2)
    if config_override(Path.cwd()):
        return 1
    import native_label_capture as capture  # standalone sibling; loads the pinned Manim stack

    if capture.__version__ != "0.21.0":
        return 1
    Path(".ready").touch()
    os.write(signal_fd, (READY + "\n").encode("ascii"))
    os.close(signal_fd)
    job = WarmJob.decode(sys.stdin.buffer.readline(MAX_MESSAGE + 1))
    neutral = Path.cwd()
    directory = Path(job.directory)
    with (directory / "render.log").open("ab", buffering=0) as log:
        os.dup2(log.fileno(), 1)
        os.dup2(log.fileno(), 2)
    # Manim reads folder config at import, not at render. Do not silently ignore a config
    # that appeared after qualification. Use exactly the attested source bytes, not a later path read.
    if config_override(directory):
        raise ValueError("Local Manim configuration changed during worker dispatch.")
    code = (directory / "scene.py").read_text(encoding="utf-8").encode("utf-8")
    if hashlib.sha256(code).hexdigest() != job.source_hash:
        raise ValueError("Compiled scene changed during worker dispatch.")
    snapshot_dir = neutral / "source" / directory.name
    snapshot_dir.mkdir(parents=True)
    snapshot = snapshot_dir / "scene.py"
    snapshot.write_bytes(code)
    os.chdir(directory)
    command = job.command(snapshot)
    if job.capture == "plain":
        capture.bound_frame_queue()
        capture.manim_cli(args=command[3:], prog_name="manim")
    else:
        sys.argv = command[1:]
        capture.render(section_source_hash=job.source_hash if job.capture == "sections" else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
