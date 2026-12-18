"""Bounded, process-private snapshots of exact compiler-generated Cairo preview prefixes."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import stat
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from ..render_identity import RenderIdentity, canonical_hash
from ..warm_native import config_override

MAX_PLAYS = 96
MAX_CLIP = 4 << 20
MAX_ATTEMPT = 16 << 20
MAX_BYTES = 32 << 20
MAX_ENTRIES = 192
CONFIG = {"frame_rate", "frame_width", "frame_height", "pixel_width", "pixel_height"}
CONSTRUCTORS = {
    "ManimColor", "Circle", "Square", "Rectangle", "Triangle", "Line", "Arrow", "Dot", "Polygon",
    "Ellipse", "Arc", "RegularPolygon", "Create", "Uncreate", "FadeIn", "FadeOut", "GrowFromCenter",
    "Rotate", "Indicate", "Transform", "ReplacementTransform", "AnimationGroup", "LaggedStart", "Wait",
}
METHODS = {"array", "scale", "shift", "move_to", "build", "set_run_time", "set_rate_func"}
ATTRIBUTES = METHODS | {"animate", "linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"}
ATOMS = {"np", "RIGHT", "UP", "rate_functions"}


def section_enabled() -> bool:
    return os.environ.get("MANIM_STUDIO_PREVIEW_SECTIONS", "0") in {"1", "true"}


def section_config_clear(directory: Path | None = None) -> bool:
    return not config_override(directory or Path.cwd())


def _safe(expression: ast.AST, objects: set[str]) -> bool:
    """A small, closed expression grammar. Unknown emitters always take the cold path."""
    for node in ast.walk(expression):
        if isinstance(node, ast.Call):
            if any(arg.arg is None for arg in node.keywords):
                return False
            if isinstance(node.func, ast.Name) and node.func.id in CONSTRUCTORS:
                continue
            if isinstance(node.func, ast.Attribute) and node.func.attr in METHODS:
                continue
            return False
        if isinstance(node, ast.Name):
            if node.id not in objects | ATOMS | CONSTRUCTORS:
                return False
        elif isinstance(node, ast.Attribute):
            if node.attr not in ATTRIBUTES:
                return False
        elif not isinstance(node, (ast.Constant, ast.List, ast.Tuple, ast.keyword, ast.Load, ast.BinOp,
                                   ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd)):
            return False
    return True


def _play_ends(code: str) -> list[int]:
    """Every initialized object, initial visibility, config and preceding operation goes into the key."""
    try:
        body = ast.parse(code).body
    except (SyntaxError, ValueError, RecursionError):
        return []
    if len(body) < 4 or [ast.unparse(n) for n in body[:2]] != ["from manim import *", "import numpy as np"]:
        return []
    for n in body[2:-1]:
        if (not isinstance(n, ast.Assign) or len(n.targets) != 1 or not isinstance(n.targets[0], ast.Attribute)
                or ast.unparse(n.targets[0]) not in {"config." + name for name in CONFIG}
                or not isinstance(n.value, ast.Constant) or type(n.value.value) not in (float, int)):
            return []
    cls = body[-1]
    if (not isinstance(cls, ast.ClassDef) or cls.name != "GeneratedScene" or cls.decorator_list or cls.keywords or cls.type_params
            or [ast.unparse(b) for b in cls.bases] != ["Scene"] or len(cls.body) != 1):
        return []
    fn = cls.body[0]
    if (not isinstance(fn, ast.FunctionDef) or fn.name != "construct" or ast.unparse(fn.args) != "self"
            or fn.decorator_list or fn.returns or fn.type_params):
        return []
    objects: set[str] = set()
    ends = []
    for stmt in fn.body:
        if not ends and isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and _safe(stmt.value, objects):
            target = ast.unparse(stmt.targets[0])
            if target == "self.camera.background_color":
                continue
            if re.fullmatch(r"obj_[a-zA-Z0-9_]+", target):
                objects.add(target)
                continue
        if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
            return []
        call = stmt.value
        if (not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name)
                or call.func.value.id != "self" or call.keywords or not all(_safe(arg, objects) for arg in call.args)):
            return []
        if not ends and call.func.attr == "add":
            continue
        if call.func.attr not in {"play", "wait"} or stmt.end_lineno is None:
            return []
        ends.append(stmt.end_lineno)
    return ends if 1 < len(ends) <= MAX_PLAYS else []


@dataclass(frozen=True)
class Clip:
    data: bytes
    sha: str


@dataclass
class PreviewSectionPlan:
    source_hash: str
    keys: tuple[str, ...]
    reuse: dict[int, Clip]
    fresh: dict[int, Clip] = field(default_factory=dict)
    hits: int = 0

    def stage(self, media: Path) -> None:
        """Only a private attempt's own files are visible to Manim; never point it at another job."""
        media.mkdir()
        indexes = {}
        for index, clip in self.reuse.items():
            (media / f"section-{index}.bin").write_bytes(clip.data)
            indexes[str(index)] = clip.sha
        (media / "section-plan.json").write_text(json.dumps({"count": len(self.keys), "reuse": indexes}), encoding="utf-8")

    def collect(self, media: Path) -> None:
        """Snapshot the bytes the writer attested when it joined the movie, before removing its private attempt."""
        proof = media / "section-result.json"
        if not proof.is_file() or proof.stat().st_size > 256 << 10:
            raise RuntimeError("Missing preview section verification report; retry without section reuse.")
        report = json.loads(proof.read_bytes())
        if report.get("sourceHash") != self.source_hash:
            raise RuntimeError("Preview renderer did not attest to the requested compiled source.")
        clips, restored = report["clips"], report["hits"]
        if not isinstance(clips, list) or len(clips) != len(self.keys):
            raise RuntimeError("Inconsistent preview section report; retry without section reuse.")
        if (not isinstance(restored, list) or len(restored) != len(set(restored)) or any(
                type(i) is not int or i not in self.reuse or not isinstance(clips[i], list)
                or len(clips[i]) != 2 or clips[i][1] != self.reuse[i].sha for i in restored)):
            raise RuntimeError("Restored preview bytes differed from their original verified section.")
        self.hits = len(restored)
        used = 0
        for i, item in enumerate(clips):
            if item is None or i in restored or not isinstance(item, list) or len(item) != 2:
                continue
            rel, digest = item
            path = media / rel
            if (path.name != f"uncached_{i:05}.mp4" or "partial_movie_files" not in path.parts
                    or not path.resolve().is_relative_to(media.resolve()) or not re.fullmatch("[0-9a-f]{64}", digest)):
                continue
            if not path.exists():
                continue  # Manim may have pruned partials after joining the completed movie.
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                    or not 0 < info.st_size <= min(MAX_CLIP, MAX_ATTEMPT - used)):
                continue
            with path.open("rb") as file:
                data = file.read(info.st_size + 1)
            if len(data) == info.st_size and hashlib.sha256(data).hexdigest() == digest:
                self.fresh[i] = Clip(data, digest)
                used += len(data)


class PreviewSections:
    """Accessed only under the manager's preview lock. No disk index, tenant paths or weak native cache hashes."""
    def __init__(self) -> None:
        self.entries: OrderedDict[str, Clip] = OrderedDict()
        self.size = 0

    def plan(self, code: str, identity: RenderIdentity, owner: str | None, scope: tuple[str, str] | None) -> PreviewSectionPlan | None:
        if (not section_enabled() or not scope or not all(scope) or not section_config_clear()
                or not identity.environment.cacheable or identity.environment.engine_version != "0.21.0" or not identity.ir_digest
                or identity.environment.dependencies.get("renderer") != "cairo"
                or identity.render_profile.get("quality") != "preview"
                or hashlib.sha256(code.encode()).hexdigest() != identity.source_hash):
            return None
        ends = _play_ends(code)
        if not ends:
            return None
        # The full artifact still uses the entire RenderIdentity. Only these partials replace its
        # full-source/full-IR pair with the exact compiler prefix (including all object creation).
        base = identity.model_dump(mode="json", by_alias=True, exclude={"ir_digest", "source_hash"})
        salt = canonical_hash(["local-studio-preview-prefix-v1", owner, *scope, base])
        prefix = hashlib.sha256(bytes.fromhex(salt))
        lines = code.splitlines(keepends=True)
        keys = []
        reuse = {}
        start = used = 0
        for i, end in enumerate(ends):
            prefix.update("".join(lines[start:end]).encode())
            start = end
            key = prefix.hexdigest()
            keys.append(key)
            clip = self.entries.get(key)
            if clip is not None and used + len(clip.data) <= MAX_ATTEMPT:
                self.entries.move_to_end(key)
                reuse[i] = clip
                used += len(clip.data)
        return PreviewSectionPlan(identity.source_hash, tuple(keys), reuse)

    def publish(self, plan: PreviewSectionPlan) -> None:
        """Called only after complete movie decode, profile check and stable before/after environment."""
        for index, clip in plan.fresh.items():
            key = plan.keys[index]
            prev = self.entries.pop(key, None)
            if prev:
                self.size -= len(prev.data)
            self.entries[key] = clip
            self.size += len(clip.data)
            while self.size > MAX_BYTES or len(self.entries) > MAX_ENTRIES:
                self.size -= len(self.entries.popitem(last=False)[1].data)
