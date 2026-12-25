"""Render runtime traceback source-mapping, sandbox policy, and memory-profile telemetry."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter

from ..account_context import hosted_mode
from ..config import get_settings
from ..native_failure import FAILURE_FILE, NOTES_FILE
from ..schemas import SourceMapEntry, ValidationIssue
from ..services.audio import AudioServiceError
from ..telemetry import record as record_telemetry
from .progress import ProgressReader, RenderStalled, RenderTimeLimit

_source_map_adapter = TypeAdapter(list[SourceMapEntry])
# sandbox_transport.BUSY: the broker had no free slot. Not imported: that module needs Unix sockets.
SANDBOX_BUSY = 75


def sandbox_required() -> bool:
    """Run Manim only inside the disposable render sandbox: always when hosted, and on a private renderer that sets
    MANIM_STUDIO_RENDER_SANDBOX=required."""
    return hosted_mode() or get_settings().render.sandbox_mode in {"required", "1", "true"}


def _record_sandbox_memory(job_id: str, attempt: int, media_dir: Path) -> None:
    """Log the render sandbox's memory peak per phase (sandbox_transport.MemoryProfile) next to the attempt."""
    try:
        profile = json.loads((media_dir / "render-memory.json").read_bytes())
        phases = profile["phases"]
        fields = {f"{phase}_peak_bytes": phases.get(phase) for phase in ("rendering", "encoding", "collecting")}
        fields.update(limit_bytes=profile["limitBytes"], peak_bytes=profile["peakBytes"], oom_kills=profile["oomKills"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return  # Local renders have no sandbox; an older sandbox image sends no profile.
    if all(value is None or type(value) is int for value in fields.values()):
        record_telemetry("render_memory", job_id=job_id, attempt=attempt, **fields)


def _runtime_diagnostics(job_dir: Path, log_path: Path) -> list[ValidationIssue]:
    source_map_path = job_dir / "source-map.json"
    if not source_map_path.is_file():
        return []
    try:
        source_map = _source_map_adapter.validate_json(source_map_path.read_bytes())
        with log_path.open("rb") as log:
            log.seek(-min(log_path.stat().st_size, 128 * 1024), os.SEEK_END)
            tail = log.read().decode("utf-8", errors="replace")
    except (OSError, ValueError):
        return []
    # Rich may abbreviate the start of the path. The UUID suffix distinguishes
    # the generated file from Manim's own scene/scene.py frames.
    source = re.escape(job_dir.name.rsplit("-", 1)[-1]) + r"[/\\]scene\.py"
    # Rich draws the traceback in a fixed-width box and wraps a long path onto the next box line.
    unboxed = re.sub(r"[ \t]*[│|][ \t]*\r?\n[ \t]*[│|][ \t]?", "", tail)
    frames = re.findall(
        rf'^\s*File "[^"\n]*{source}", line (\d+)|{source}:(\d+)\s*in\b',
        unboxed,
        re.MULTILINE,
    )
    exceptions = re.findall(r"^([A-Za-z_]\w*(?:Error|Exception)):", tail, re.MULTILINE)
    description = exceptions[-1] if exceptions else "an error"
    for plain_line, rich_line in reversed(frames):
        line = int(plain_line or rich_line)
        matches = [entry for entry in source_map if entry.start_line <= line <= entry.end_line]
        if matches:
            return [
                ValidationIssue(
                    code="render.runtime",
                    message=f"Manim reported {description} at generated line {line}.",
                    nodeId=entry.node_id,
                    projectId=entry.project_id,
                    sceneId=entry.scene_id,
                    eventId=entry.event_id,
                    sourceLine=line,
                    operation=entry.operation,
                    parameters=entry.parameters,
                    resolution="Check this block's parameters and connections, then render again.",
                )
                for entry in matches
            ]
    return []


# Classification -------------------------------------------------------------------------------------------------------
_MATH_ERRORS = frozenset({"ZeroDivisionError", "OverflowError", "FloatingPointError"})
_MATH_VALUE = re.compile(r"math domain|domain error|must be positive|cannot convert float|not finite|nan|inf(?:inity)?\b", re.IGNORECASE)
_OPENGL = re.compile(r"moderngl|glcontext|opengl|pyglet|\begl\b|libGL|wgl|GLSL|framebuffer", re.IGNORECASE)
_MEMORY = re.compile(r"MemoryError|Unable to allocate|bad_alloc|out of memory|oom", re.IGNORECASE)
_TEX_WRAPPER = re.compile(r"\\special\{dvisvgm:raw [^}]*\}")
_TEX_ADVICE = ("Install a LaTeX distribution with dvisvgm (MiKTeX or TeX Live) on the computer that renders, turn on built-in "
               "formulas, or use a renderer that has LaTeX.")


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_bytes())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _source_map(job_dir: Path) -> list[SourceMapEntry]:
    try:
        return _source_map_adapter.validate_json((job_dir / "source-map.json").read_bytes())
    except (OSError, ValueError):
        return []


def _log_tail(log_path: Path) -> str:
    try:
        with log_path.open("rb") as log:
            log.seek(-min(log_path.stat().st_size, 128 * 1024), os.SEEK_END)
            return log.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def _attributed(code: str, message: str, resolution: str, entries: list[SourceMapEntry], line: int | None = None
                ) -> list[ValidationIssue]:
    """One issue per block on the failing line, or a single one without a block."""
    unique = list({entry.node_id: entry for entry in entries}.values())
    return [ValidationIssue(
        code=code, message=message, resolution=resolution, nodeId=entry.node_id, projectId=entry.project_id,
        sceneId=entry.scene_id, eventId=entry.event_id, sourceLine=line, operation=entry.operation,
        parameters=entry.parameters) for entry in unique] or [ValidationIssue(code=code, message=message, resolution=resolution)]


def _current_block(reader: ProgressReader | None, source_map: list[SourceMapEntry]) -> list[SourceMapEntry]:
    progress = reader.progress() if reader is not None else None
    if progress is None or progress.current_node_id is None:
        return []
    entries = [entry for entry in source_map if entry.node_id == progress.current_node_id]
    return [entry for entry in entries if entry.event_id is not None][:1] or entries[:1]


def failure_issues(job_dir: Path, media_dir: Path, log_path: Path, return_code: int,
                   reader: ProgressReader | None = None) -> list[ValidationIssue]:
    """Why ManimCE stopped, in words a lesson author can act on. Never empty."""
    source_map, failure, tail = _source_map(job_dir), _json(media_dir / FAILURE_FILE), _log_tail(log_path)
    kind, detail = str(failure.get("type") or ""), " ".join(str(failure.get("message") or "").split())[:300]
    line, entries = None, []
    for frame in reversed(failure.get("frames") or []):  # The innermost line of the scene that belongs to a block.
        line = frame.get("line")
        entries = [entry for entry in source_map if entry.start_line <= line <= entry.end_line]
        block = reader.plan.blocks.get(line) if reader is not None and not entries else None
        if block is not None:  # The first line of a grouped play() call.
            entries = [entry for entry in source_map if entry.node_id == block.node_id and entry.event_id == block.event_id]
        if entries:
            break
    entries = entries or _current_block(reader, source_map)
    tex = failure.get("tex") or None
    chain = "\n".join(map(str, failure.get("chain") or ()))
    if tex is not None:
        formula = " ".join(_TEX_WRAPPER.sub("", str(tex.get("expression") or "")).split())[:120]
        if tex.get("missing"):
            return _attributed("render.tex_missing", f"This formula needs LaTeX, which is not installed here: {formula}",
                               _TEX_ADVICE, entries, line)
        if kind == "FormulaUnsupported":
            return _attributed("render.formula_unsupported", f"The built-in formulas cannot draw this one: {formula}. {detail}",
                               "Write it in a simpler way, or switch formulas to LaTeX.", entries, line)
        reason = f" LaTeX says: {tex['error']}" if tex.get("error") else ""
        return _attributed("render.tex_syntax", f"LaTeX could not read this formula: {formula}.{reason}",
                           "Correct the formula in this block, then render again.", entries, line)
    if _MEMORY.search(chain) or kind == "MemoryError" or return_code in {137, -9} or "OOM" in tail[-2000:]:
        return _attributed("render.memory", "The render ran out of memory.",
                           "Switch to Preview quality, render a shorter range, or use fewer surfaces and points.", entries, line)
    if kind and _OPENGL.search(f"{chain}\n{tail if not failure.get('frames') else ''}") and "--renderer opengl" in tail:
        return _attributed("render.opengl", f"The graphics card could not draw this scene: {detail or kind}.",
                           "Switch the renderer to Cairo, or update the graphics driver.", entries, line)
    if kind in _MATH_ERRORS or (kind == "ValueError" and _MATH_VALUE.search(detail)):
        return _attributed("render.expression", f"An expression has no value at some point ({detail or kind}).",
                           "Limit the range or the tracker values so that the expression is defined everywhere.", entries, line)
    if kind and entries:
        return _attributed("render.runtime", f"Manim reported {kind} at generated line {line}." if line else
                           f"Manim reported {kind}: {detail}.",
                           "Check this block's parameters and connections, then render again.", entries, line)
    parsed = _runtime_diagnostics(job_dir, log_path)
    if parsed:
        return parsed
    last = f" {kind}: {detail}" if kind else ""
    return _attributed("render.process", f"Manim stopped with exit code {return_code}.{last}",
                       "Open the full log to see what Manim printed last, then render again.", entries)


def stopped_issues(error: Exception, job_dir: Path, reader: ProgressReader | None) -> list[ValidationIssue]:
    """Issues for a render that this worker stopped, or that failed after Manim had finished."""
    entries = _current_block(reader, _source_map(job_dir))
    if isinstance(error, (RenderStalled, RenderTimeLimit)):
        faster = "Use Preview quality" + (", the graphics card (OpenGL)" if reader and reader.plan.three_d else "")
        return _attributed("render.stalled" if isinstance(error, RenderStalled) else "render.time_limit", str(error),
                           f"{faster} or render one chapter at a time. Fewer surface steps and points also help.", entries)
    clip = getattr(error, "clip", None)
    if isinstance(error, AudioServiceError) or clip is not None:
        name = f'"{clip.label or clip.id}"' if clip is not None else "the soundtrack"
        return [ValidationIssue(code="render.audio", message=f"The sound could not be added because of {name}: {error}",
                                targetId=clip.id if clip is not None else None, property="audio",
                                resolution="Replace or mute this clip, then render again. The picture is kept, so it will be quick.")]
    return []


def finished_notes(job_dir: Path, media_dir: Path) -> list[ValidationIssue]:
    """Things a finished render drew differently from what the author expects."""
    broken = _json(media_dir / NOTES_FILE).get("notFinite") or {}
    if not isinstance(broken, dict) or not broken:
        return []
    source_map = _source_map(job_dir)
    try:
        code = (job_dir / "scene.py").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    issues = []
    for variable, animation in list(broken.items())[:10]:
        line = next((number for number, text in enumerate(code, 1) if text.strip().startswith(f"{variable} = ")), None)
        entries = [entry for entry in source_map if line and entry.start_line <= line <= entry.end_line]
        if entries:
            issues += _attributed(
                "render.not_finite", f"This block disappears at animation {animation}: its position is not a number there.",
                "Limit the range or the tracker values so that the expression is defined everywhere.", entries, line)
    return issues
