from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol

from .compiler import compile_graph
from .config import source_checkout_root
from .schemas import CompileResult, NodeGraph, SceneConfig, TimelineEvent
from .validator import ValidationOutcome, validate_graph

RenderBackend = Literal["cairo", "opengl"]
_SUPPORTED_RENDERERS = frozenset({"cairo", "opengl"})


@lru_cache(maxsize=1)
def renderer_capabilities() -> dict[str, Any]:
    """Probe local rendering backends, GPU/NVENC availability, and Colab CLI presence."""
    opengl = importlib.util.find_spec("moderngl") is not None and importlib.util.find_spec("pyglet") is not None
    nvenc = False
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        try:
            encoders = subprocess.run(
                [ffmpeg, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                check=False,
            )
            nvenc = "h264_nvenc" in (encoders.stdout or "")
        except (OSError, subprocess.SubprocessError):
            nvenc = False
    gpu_name: str | None = None
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            probe = subprocess.run(
                [nvidia_smi, "--query-gpu=name", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
                check=False,
            )
            if probe.returncode == 0 and probe.stdout.strip():
                gpu_name = probe.stdout.strip().splitlines()[0].strip()
        except (OSError, subprocess.SubprocessError):
            gpu_name = None
    colab_cli = shutil.which("colab") is not None
    if not colab_cli:
        checkout = source_checkout_root(Path(__file__).resolve().parent.parent)
        if checkout is not None:
            workspace_bin = checkout.parent / ".colab-tools" / "bin"
            colab_cli = (workspace_bin / "colab.exe").is_file() or (workspace_bin / "colab").is_file()
    return {
        "cairo": True,
        "opengl": opengl,
        "nvenc": nvenc,
        "gpuName": gpu_name,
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
        return validate_graph(graph, timeline)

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
