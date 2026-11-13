"""Component definition builders shared by the registry and the catalog families.

Kept free of app imports so catalog modules can import it without a cycle through the registry.
"""
from __future__ import annotations

from typing import Any

ANIMATION_KINDS = {
    "create", "write", "fade_in", "fade_out", "grow", "rotate", "scale", "shift",
    "move_to", "indicate", "wiggle", "flash", "circumscribe", "uncreate", "transform",
    "replacement_transform", "move_along_path", "wait", "transform_matching_tex", "apply_matrix",
    "animate_tracker",
}
CONTROL_KINDS = {"control_sequence", "control_parallel", "control_repeat", "control_verify_expression",
                 "control_verify_point", "control_verify_force", "control_verify_matrix", "control_verify_path_position",
                 "control_verify_tangent"}
ANALYTIC_PATH_KINDS = {"projectile_path", "kinematic_path", "oscillation_path", "spring_path"}
SCENE_KINDS = {
    "scene_create", "scene_configure_camera", "scene_set_background",
    "scene_configure_resolution", "scene_set_frame_rate",
}


def _p(kind: str, default: Any, **extra: Any) -> dict[str, Any]:
    return {"type": kind, "default": default, **extra}


def _port(port_id: str, label: str, data_type: str, *, required: bool = False, multiple: bool = False,
          capabilities: list[str] | None = None,
          requires_capabilities: list[str] | None = None) -> dict[str, Any]:
    port = {"id": port_id, "label": label, "type": data_type, "required": required, "multiple": multiple}
    if capabilities:
        port["capabilities"] = capabilities
    if requires_capabilities:
        port["requiresCapabilities"] = requires_capabilities
    return port


def _node(component_id: str, name: str, category: str, description: str, kind: str,
          parameters: dict[str, Any] | None = None,
          inputs: list[dict[str, Any]] | None = None,
          outputs: list[dict[str, Any]] | None = None,
          tags: list[str] | None = None,
          execution_behavior: str | None = None,
          subcategory: str | None = None) -> dict[str, Any]:
    if execution_behavior is None:
        execution_behavior = ("animation" if kind in ANIMATION_KINDS else
                              "control" if kind in CONTROL_KINDS else
                              "scene" if kind in SCENE_KINDS else "object")
    return {
        "id": component_id, "version": "1.0.0", "name": name,
        "category": category, "subcategory": subcategory or category,
        "description": description, "engine": "manim_ce",
        "kind": kind, "executionBehavior": execution_behavior,
        "parameters": parameters or {}, "inputs": inputs or [],
        "outputs": outputs if outputs is not None else [_port("object", "Object", "mobject")],
        "tags": tags or [],
    }


COLOR = _p("color", "#58a6ff")
OBJECT = [_port("object", "Object", "mobject")]
MOBJECT_INPUT = [_port("object", "Object", "mobject", required=True)]
SCENE_OUTPUT = [_port("scene", "Scene", "scene")]
SCENE_INPUT = [_port("scene", "Scene", "scene", required=True)]
COORDINATE_SYSTEM_INPUT = [_port("axes", "Coordinate System", "mobject", required=True,
                                 requires_capabilities=["coordinate_system"])]
TRACKER_INPUT = [_port("tracker", "Scalar Tracker", "tracker", required=True)]
