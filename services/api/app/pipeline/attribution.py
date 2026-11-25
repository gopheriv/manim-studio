"""Placing a vision finding that names no block on the blocks it is about.

A vision reviewer can describe a problem without naming a block. Such a finding is placed on blocks only from evidence
the run already has, never from the reviewer's wording:

- the visual twin: which blocks are on screen at the finding's time, and where it estimates them;
- the preview's native capture: which blocks it measured on that frame and their pixel bounds. These win over the twin's
  estimates, and a block the capture found off screen on that frame is not a candidate;
- the region of the frame the reviewer gave, when it gave one.

A finding is attributed only when that evidence leaves one block, or for an overlap one overlapping pair. Containers
(axes and planes that other blocks are drawn on) and two blocks drawn on the same axes are never taken as an overlapping
pair: a curve, its tangent and their axes coincide by design, and the twin gives them the same box. Anything else is
ambiguous and left for manual review with its frame and candidates; a single block is never guessed. The user's blocks
can be candidates and subjects but are never repair targets.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Literal

from ..ir import AnimationSceneIR
from ..registry import COMPONENT_BY_ID
from .visual_twin import TEXT_KINDS, frame_objects

Region = tuple[float, float, float, float]  # left, top, right, bottom as fractions of the frame, origin at the top left
Outcome = Literal["attributed", "ambiguous", "protected", "unlocated", "not_repairable"]

LAYOUT_TYPES = frozenset({"clipping", "unreadable_label", "overlap", "layout"})
CONTAINER_KINDS = frozenset({"axes", "number_plane", "plot_complex_plane", "plot_number_line", "plot_polar_plane",
                             "three_d_axes"})
EDGE = 0.01  # a block within 1% of the frame edge, or past it, reaches the edge
REGION_PADDING = 0.02  # a reviewer's region is approximate


@dataclass(frozen=True)
class Candidate:
    """A block that may be on screen on a reviewed frame."""
    node_id: str
    kind: str
    text: bool
    region: Region | None  # None when neither the native capture nor the twin places it
    axes: str | None  # the block it is drawn on, through its axes input


@dataclass
class Attribution:
    outcome: Outcome
    detail: str
    candidates: list[str] = field(default_factory=list)  # every block that could be the one meant on that frame
    subjects: list[str] = field(default_factory=list)  # the blocks the evidence singles out, the user's included
    node_ids: list[str] = field(default_factory=list)  # the run's own adjustable subjects, which a repair may edit

    def record(self) -> dict[str, Any]:
        return {"outcome": self.outcome, "candidates": self.candidates, "subjects": self.subjects,
                "nodeIds": self.node_ids, "detail": self.detail[:300]}


def clean_region(values: Any) -> Region | None:
    """A reviewer's region clamped to the frame, or None when it is missing or encloses nothing."""
    if not isinstance(values, list | tuple) or len(values) != 4:
        return None
    try:
        left, top, right, bottom = (min(1.0, max(0.0, float(value))) for value in values)
    except (TypeError, ValueError):
        return None
    if not (right > left and bottom > top):
        return None
    return round(left, 4), round(top, 4), round(right, 4), round(bottom, 4)


def frame_candidates(ir: AnimationSceneIR, times: Iterable[float], samples: Iterable[Any] = (),
                     pixel_size: tuple[int, int] | None = None) -> dict[float, list[Candidate]]:
    """The blocks that may be on screen at each time, placed by native bounds when measured, else by the twin."""
    wanted = sorted(set(times))
    twin, unplaced, (frame_width, frame_height) = frame_objects(ir, wanted)
    kinds = {node.id: COMPONENT_BY_ID[node.component_id]["kind"] for node in ir.nodes}
    drawn_on = {connection.target.node_id: connection.source.node_id for connection in ir.connections
                if connection.target.handle == "axes"}
    native = list(samples)
    result: dict[float, list[Candidate]] = {}
    for time in wanted:
        located: dict[str, Region | None] = {}
        text: set[str] = set()
        for obj in twin[time]:
            left, bottom, right, top = obj.bounds
            located[obj.node_id] = ((left + frame_width / 2) / frame_width, (frame_height / 2 - top) / frame_height,
                                    (right + frame_width / 2) / frame_width, (frame_height / 2 - bottom) / frame_height)
            if obj.text:
                text.add(obj.node_id)
        for node_id in unplaced:
            located.setdefault(node_id, None)
        sample = next((item for item in native if abs(item.time - time) < 1e-6), None)
        if sample is not None:
            seen = set(sample.measured_object_ids) | set(sample.native_label_ids) | set(sample.object_bounds)
            for node_id in set(sample.layout_object_ids) - seen:
                located.pop(node_id, None)  # the capture measured it off screen on this frame
            for node_id in seen:
                located.setdefault(node_id, None)
            text.update(sample.native_label_ids)
            if pixel_size and all(pixel_size):
                width, height = pixel_size
                for node_id, (left, top, right, bottom) in sample.object_bounds.items():
                    located[node_id] = (left / width, top / height, right / width, bottom / height)
        result[time] = [Candidate(node_id, kinds[node_id], node_id in text or kinds[node_id] in TEXT_KINDS, region,
                                  drawn_on.get(node_id))
                        for node_id, region in sorted(located.items()) if node_id in kinds]
    return result


def attribute(issue_type: str, region: Region | None, candidates: list[Candidate], protected: set[str],
              editable: Callable[[str], bool]) -> Attribution:
    """Place one finding on blocks, or say why it cannot be placed."""
    if not candidates:
        return Attribution("unlocated", "Neither the visual twin nor the native capture shows a block on this frame.")
    pool = candidates
    if region is not None:
        pool = [item for item in candidates if item.region is None or _meets(item.region, region)]
        if not pool:
            return Attribution("unlocated", "No block on this frame lies in the region the review gave.", _ids(candidates))
    names = _ids(pool)
    if issue_type not in LAYOUT_TYPES:
        return Attribution("not_repairable", "Only layout findings (clipping, an unreadable label, an overlap or layout) "
                                             "can drive a targeted repair.", names)
    subjects, reason = _subjects(issue_type, pool, " in the region the review gave" if region is not None else "")
    if not subjects:
        return Attribution("ambiguous", reason, names)
    owned = [node_id for node_id in subjects if node_id not in protected]
    if not owned:
        return Attribution("protected", f"Only the user's blocks ({', '.join(subjects)}) fit this finding: {reason}. "
                                        "The user's blocks are never edited.", names, subjects)
    targets = [node_id for node_id in owned if editable(node_id)]
    if not targets:
        return Attribution("not_repairable", f"{reason[:1].upper()}{reason[1:]}, but {', '.join(owned)} has no position "
                                             "or size parameter a repair can adjust.", names, subjects)
    kept = [node_id for node_id in subjects if node_id in protected]
    note = f" The user's block {', '.join(kept)} stays unchanged." if kept else ""
    return Attribution("attributed", f"Placed on {', '.join(targets)}: {reason}.{note}", names, subjects, targets)


def _subjects(issue_type: str, pool: list[Candidate], where: str) -> tuple[list[str], str]:
    if issue_type == "overlap":
        containers = {item.axes for item in pool if item.axes} | {item.node_id for item in pool if item.kind in CONTAINER_KINDS}
        parts = [item for item in pool if item.node_id not in containers]
        pairs = [(first, second) for first, second in combinations(parts, 2)
                 if not (first.axes and first.axes == second.axes)
                 and (first.region is None or second.region is None or _shared(first.region, second.region) > 0)]
        if len(pairs) == 1:
            first, second = pairs[0]
            placed = first.region is not None and second.region is not None
            return [first.node_id, second.node_id], (
                f"they are the only blocks on this frame{where} whose bounds overlap" if placed
                else f"they are the only blocks on this frame{where} that could overlap")
        if not pairs:
            return [], f"No two blocks on this frame{where} overlap in the native bounds or the twin's estimates."
        listed = "; ".join(f"{first.node_id} and {second.node_id}" for first, second in pairs[:4])
        return [], f"{len(pairs)} pairs of blocks on this frame{where} could overlap ({listed})."
    if issue_type == "unreadable_label":
        chosen, single, plural = [item for item in pool if item.text], "label", "labels"
    elif issue_type == "clipping":
        chosen = [item for item in pool if item.region is None or _at_edge(item.region)]
        single, plural = "block that reaches the frame edge", "blocks that reach the frame edge"
    else:
        chosen, single, plural = pool, "block", "blocks"
    if len(chosen) == 1:
        return [chosen[0].node_id], f"it is the only {single} on this frame{where}"
    if not chosen:
        return [], f"No {single} is on this frame{where}."
    return [], f"{len(chosen)} {plural} on this frame{where} could be the one meant."


def _ids(items: list[Candidate]) -> list[str]:
    return [item.node_id for item in items]


def _meets(first: Region, second: Region) -> bool:
    return (first[0] < second[2] + REGION_PADDING and first[2] > second[0] - REGION_PADDING
            and first[1] < second[3] + REGION_PADDING and first[3] > second[1] - REGION_PADDING)


def _shared(first: Region, second: Region) -> float:
    width = min(first[2], second[2]) - max(first[0], second[0])
    height = min(first[3], second[3]) - max(first[1], second[1])
    return width * height if width > 0 and height > 0 else 0.0


def _at_edge(region: Region) -> bool:
    return region[0] <= EDGE or region[1] <= EDGE or region[2] >= 1 - EDGE or region[3] >= 1 - EDGE
