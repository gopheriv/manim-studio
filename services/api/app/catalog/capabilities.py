"""What each block needs from the renderer, worked out from the block itself. `/api/components` adds it to every block."""
from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any

from ..bindings import all_bindable
from ..ir import compute_scene_requirements, typesets_formulas
from ..registry import ANALYTIC_PATH_KINDS, COMPONENT_BY_ID, COMPONENTS
from ..scene_evaluator import preview_support

# Blocks with handles of their own on the stage (apps/web/src/stage/gizmos.ts has the same list).
STAGE_HANDLES = frozenset({
    "geometry.circle", "geometry.dot", "geometry.square", "geometry.rectangle", "geometry.ellipse", "geometry.line",
    "geometry.arrow", "geometry.vector", "geometry.polygon", "typography.text", "reactive.point_on_graph",
})

# Meshes of many faces or curves, which Cairo draws one by one on every frame.
_MESHES = {"Surface", "Sphere", "Torus", "Cone", "Cylinder", "ArrowVectorField", "StreamLines"}

# Every other block draws the same picture with both renderers (see native_opengl.py).
CAIRO_ONLY_KINDS = {"layout_set_sheen": "Sheen has no OpenGL version."}


def draws(component: Mapping[str, Any]) -> bool:
    return any(port["type"] in {"mobject", "axes"} for port in component["outputs"])


def _placement(component: Mapping[str, Any], three_d: bool) -> str:
    """Whether an author can put the block anywhere, or another block or the 3D scene decides where it is."""
    # A motion path is part of a calculation: what moves along it is worked out from its own numbers.
    if three_d or not draws(component) or component["kind"] in ANALYTIC_PATH_KINDS:
        return "fixed"
    return "anchored" if any(port.get("required") for port in component["inputs"]) else "free"


def _cost(component: Mapping[str, Any], three_d: bool) -> str:
    if _MESHES & set(component.get("manimSymbols", ())):
        return "heavy"
    return "moderate" if three_d or component["kind"].startswith("binding_trace") else "fast"


def _capabilities(component: Mapping[str, Any]) -> dict[str, object]:
    kind = component["kind"]
    defaults = {name: spec.get("default") for name, spec in component["parameters"].items()}
    three_d = compute_scene_requirements([component]).needs_3d
    return {
        # An animation or a value works in any scene, so it does not decide the dimension.
        "dimension": "3d" if three_d else "2d" if draws(component) else "both",
        "requiresTex": typesets_formulas(kind, component.get("manimSymbols", ()), defaults),
        "opengl": kind not in CAIRO_ONLY_KINDS,
        "previewSupport": preview_support(kind, component["executionBehavior"]),
        "stageEditable": component["id"] in STAGE_HANDLES,
        "placement": _placement(component, three_d),
        "costHint": _cost(component, three_d),
        # Parameters that can follow other blocks by an expression (bindings.py).
        "bindable": list(all_bindable()[component["id"]]) if component["id"] in COMPONENT_BY_ID else [],
    }


@lru_cache(maxsize=1)
def all_capabilities() -> dict[str, dict[str, object]]:
    return {component["id"]: _capabilities(component) for component in COMPONENTS}


def with_capabilities(component: Mapping[str, Any]) -> dict[str, object]:
    known = component["id"] in COMPONENT_BY_ID
    return {**component, "capabilities": all_capabilities()[component["id"]] if known else _capabilities(component)}
