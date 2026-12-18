"""Render runtime traceback source-mapping, sandbox policy, and memory-profile telemetry."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from pydantic import TypeAdapter

from ..account_context import hosted_mode
from ..config import get_settings
from ..schemas import SourceMapEntry, ValidationIssue
from ..telemetry import record as record_telemetry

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
