from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from .compiler import compile_graph
from .schemas import CompileResult, NodeGraph, SceneConfig, TimelineEvent
from .validator import ValidationOutcome, validate_graph


class AnimationEngine(Protocol):
    """Compiler and renderer boundary used by the API and render worker."""

    engine_id: str

    def validate(self, graph: NodeGraph, timeline: list[TimelineEvent]) -> ValidationOutcome: ...

    def compile(self, graph: NodeGraph, timeline: list[TimelineEvent], scene: SceneConfig, *,
                project_id: str | None = None, scene_id: str | None = None) -> CompileResult: ...

    def render_command(self, source: Path, media_dir: Path, quality: str) -> list[str]: ...


class ManimCEEngine:
    engine_id = "manim_ce"

    def validate(self, graph: NodeGraph, timeline: list[TimelineEvent]) -> ValidationOutcome:
        return validate_graph(graph, timeline)

    def compile(self, graph: NodeGraph, timeline: list[TimelineEvent], scene: SceneConfig, *,
                project_id: str | None = None, scene_id: str | None = None) -> CompileResult:
        return compile_graph(graph, timeline, scene, project_id=project_id, scene_id=scene_id)

    def render_command(self, source: Path, media_dir: Path, quality: str) -> list[str]:
        quality_flags = {"preview": "-ql", "production": "-qh"}
        try:
            quality_flag = quality_flags[quality]
        except KeyError as error:
            raise ValueError(f"Unsupported ManimCE render quality '{quality}'.") from error
        return [
            sys.executable,
            "-m",
            "manim",
            quality_flag,
            # Skip Manim's PyPI version check: it is a network request on every render (about 40 s here when the
            # connection is slow, and a delay offline) and a local studio has no use for the notice.
            "--silent",
            "--renderer",
            "cairo",
            "--format",
            "mp4",
            "--media_dir",
            str(media_dir),
            str(source),
            "GeneratedScene",
        ]


_ENGINES: dict[str, AnimationEngine] = {"manim_ce": ManimCEEngine()}


def get_engine(engine_id: str = "manim_ce") -> AnimationEngine:
    try:
        return _ENGINES[engine_id]
    except KeyError as error:
        raise ValueError(f"Unsupported animation engine '{engine_id}'.") from error
