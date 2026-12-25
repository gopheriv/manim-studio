from __future__ import annotations

import importlib.util
import json
import math
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Any, Protocol

from .bypass import active_scene
from .compiler import compile_graph
from .config import source_checkout_root
from .render_identity import renderer_environment
from .schemas import CompileResult, NodeGraph, SceneConfig, TimelineEvent
from .tool_lookup import find_tool
from .validator import ValidationOutcome, validate_graph

_SUPPORTED_RENDERERS = frozenset({"cairo", "opengl"})


_PROBE_SECONDS = 10
_RETRY_SECONDS = 60
_probe_lock = Lock()


class _TooSlow(Exception):
    """The computer was too busy to answer, which says nothing about what it can do."""


def _answer(command: list[str], timeout: float = _PROBE_SECONDS, *, checked: bool = True) -> str | None:
    """What a tool prints, or None when it is missing, fails or takes too long."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                timeout=timeout, check=False, stdin=subprocess.DEVNULL, env=renderer_environment())
    except subprocess.TimeoutExpired as error:
        raise _TooSlow from error
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 or not checked else None


def _probe_opengl() -> dict[str, Any]:
    if importlib.util.find_spec("moderngl") is None or importlib.util.find_spec("pyglet") is None:
        return {"opengl": False, "openglDetail": "ModernGL is not installed there."}
    try:
        answer = json.loads(_answer([sys.executable, str(Path(__file__).with_name("opengl_probe.py"))]) or "{}")
    except _TooSlow:
        return {"opengl": False, "openglDetail": "it did not finish a test image in time. The computer may be busy; "
                                                 "it is tried again in a minute.", "unfinished": True}
    except ValueError:
        answer = {}
    if not answer.get("drawn"):
        return {"opengl": False, "openglDetail": "it could not draw a test image. A graphics driver with OpenGL 3.3 is needed."}
    return {"opengl": True, "openglDetail": None, "glRenderer": str(answer["renderer"])[:120], "glVersion": str(answer["version"])[:120]}


def _probe_nvenc() -> bool | None:
    """Whether the graphics card really encodes: FFmpeg lists the encoder on computers without such a card too."""
    ffmpeg = shutil.which("ffmpeg", path=renderer_environment().get("PATH"))
    try:
        return ffmpeg is not None and _answer([
            ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "color=black:s=256x256:r=10:d=0.2",
            "-pix_fmt", "yuv420p", "-c:v", "h264_nvenc", "-f", "null", "-"]) is not None
    except _TooSlow:
        return None


def _probe_gpu_name() -> str | None:
    tool = shutil.which("nvidia-smi")
    try:  # With the full environment: the driver tool needs more of it than Manim does.
        answer = subprocess.run([tool, "--query-gpu=name", "--format=csv,noheader"], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=3, check=True).stdout if tool else None
    except (OSError, subprocess.SubprocessError):
        return None
    return answer.strip().splitlines()[0].strip() if answer and answer.strip() else None


@lru_cache(maxsize=1)
def _hardware() -> tuple[dict[str, Any], float]:
    """What was found, and when an unfinished test is worth repeating."""
    with ThreadPoolExecutor(max_workers=3) as pool:
        opengl, nvenc, gpu = pool.submit(_probe_opengl), pool.submit(_probe_nvenc), pool.submit(_probe_gpu_name)
        found = {"glRenderer": None, "glVersion": None, **opengl.result(), "nvenc": bool(nvenc.result()), "gpuName": gpu.result()}
    unfinished = bool(found.pop("unfinished", False)) or nvenc.result() is None
    return found, time.monotonic() + _RETRY_SECONDS if unfinished else math.inf


def renderer_capabilities(*, refresh: bool = False) -> dict[str, Any]:
    """What this computer can really do: OpenGL and NVENC are tried once per process, the tools are looked up each time."""
    with _probe_lock:  # Several requests at startup share one probe.
        if refresh:
            _hardware.cache_clear()
        hardware, again_at = _hardware()
        if time.monotonic() >= again_at:
            _hardware.cache_clear()
            hardware, _ = _hardware()
    path = renderer_environment().get("PATH")
    colab_cli = find_tool("colab", None) is not None
    if not colab_cli:
        checkout = source_checkout_root(Path(__file__).resolve().parent.parent)
        if checkout is not None:
            workspace_bin = checkout.parent / ".colab-tools" / "bin"
            colab_cli = (workspace_bin / "colab.exe").is_file() or (workspace_bin / "colab").is_file()
    return {
        "cairo": True,
        **hardware,
        "verifiedBackends": ["cairo", "opengl"] if hardware["opengl"] else ["cairo"],
        "tex": all(find_tool(name, path) for name in ("latex", "dvisvgm")),
        "ffmpeg": all(find_tool(name, path) for name in ("ffmpeg", "ffprobe")),
        "formulas": ["latex", "builtin"],
        "colabCli": colab_cli,
    }


class AnimationEngine(Protocol):
    """Compiler and renderer boundary used by the API and render worker."""

    engine_id: str

    def validate(self, graph: NodeGraph, timeline: list[TimelineEvent]) -> ValidationOutcome: ...

    def compile(self, graph: NodeGraph, timeline: list[TimelineEvent], scene: SceneConfig, *,
                project_id: str | None = None, scene_id: str | None = None) -> CompileResult: ...

    def render_command(self, source: Path, media_dir: Path, quality: str, *, renderer: str = "cairo") -> list[str]: ...


class ManimCEEngine:
    engine_id = "manim_ce"

    def validate(self, graph: NodeGraph, timeline: list[TimelineEvent]) -> ValidationOutcome:
        return validate_graph(*active_scene(graph, timeline))

    def compile(self, graph: NodeGraph, timeline: list[TimelineEvent], scene: SceneConfig, *,
                project_id: str | None = None, scene_id: str | None = None) -> CompileResult:
        return compile_graph(graph, timeline, scene, project_id=project_id, scene_id=scene_id)

    def render_command(self, source: Path, media_dir: Path, quality: str, *, renderer: str = "cairo") -> list[str]:
        quality_flags = {"preview": "-ql", "production": "-qh"}
        try:
            quality_flag = quality_flags[quality]
        except KeyError as error:
            raise ValueError(f"Unsupported ManimCE render quality '{quality}'.") from error
        if renderer not in _SUPPORTED_RENDERERS:
            raise ValueError(f"Unsupported ManimCE renderer '{renderer}'.")
        command = [
            sys.executable,
            "-m",
            "manim",
            quality_flag,
            # Skip Manim's PyPI version check: it is a network request on every render (about 40 s here when the
            # connection is slow, and a delay offline) and a local studio has no use for the notice.
            "--silent",
            "--renderer",
            renderer,
        ]
        if renderer == "opengl":
            command.append("--write_to_movie")
        command.extend([
            "--format",
            "mp4",
            "--media_dir",
            str(media_dir),
            str(source),
            "GeneratedScene",
        ])
        return command


_ENGINES: dict[str, AnimationEngine] = {"manim_ce": ManimCEEngine()}


def get_engine(engine_id: str = "manim_ce") -> AnimationEngine:
    try:
        return _ENGINES[engine_id]
    except KeyError as error:
        raise ValueError(f"Unsupported animation engine '{engine_id}'.") from error
