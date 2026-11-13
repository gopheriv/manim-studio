"""Evaluate the existing ideal analytic path models in physical seconds."""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import TYPE_CHECKING, Any

from .registry import COMPONENT_BY_ID

if TYPE_CHECKING:
    from .ir import AnimationSceneIR


VALUE_KINDS = {"position_value", "velocity_value", "acceleration_value", "gravity_vector",
               "force_vector", "mass_value", "force_to_acceleration", "mechanics_net_force"}


@dataclass(frozen=True)
class AnalyticPath:
    duration: float
    position: Callable[[float], tuple[float, float]]


def analytic_path(ir: AnimationSceneIR, node_id: str) -> AnalyticPath:
    nodes = {node.id: node for node in ir.nodes}
    kinds = {node.id: COMPONENT_BY_ID[node.component_id]["kind"] for node in ir.nodes}
    inputs: dict[tuple[str, str], list[str]] = {}
    for edge in ir.connections:
        inputs.setdefault((edge.target.node_id, edge.target.handle), []).append(edge.source.node_id)
    return build_analytic_path(node_id, kinds, {key: node.parameters for key, node in nodes.items()}, inputs)


def build_analytic_path(node_id: str, kinds: dict[str, str], parameters: dict[str, dict[str, Any]],
                        inputs: dict[tuple[str, str], list[str]]) -> AnalyticPath:
    """Resolve a validated path and its quantity inputs before or after IR creation."""
    p = parameters[node_id]
    kind = kinds[node_id]

    @lru_cache(maxsize=None)
    def vector(source: str) -> tuple[float, float]:
        values = parameters[source]
        source_kind = kinds[source]
        if source_kind in {"position_value", "velocity_value", "acceleration_value", "force_vector"}:
            return float(values["x"]), float(values["y"])
        if source_kind == "gravity_vector":
            return 0, -float(values["g"])
        if source_kind == "force_to_acceleration":
            force = vector(inputs[source, "force"][0])
            mass = parameters[inputs[source, "mass"][0]]["mass"]
            return force[0]/mass, force[1]/mass
        if source_kind == "mechanics_net_force":
            forces = [vector(item) for item in inputs[source, "forces"]]
            return sum(item[0] for item in forces), sum(item[1] for item in forces)
        raise ValueError("This quantity needs native Manim evaluation.")

    if kind == "projectile_path":
        angle = math.radians(p["angle_degrees"])
        vx, vy = p["speed"]*math.cos(angle), p["speed"]*math.sin(angle)
        g, height = p["gravity"], p["initial_height"]
        duration = (vy+math.sqrt(vy*vy+2*g*height))/g
        return AnalyticPath(duration, lambda t: (vx*t, height+vy*t-.5*g*t*t))
    if kind == "kinematic_path":
        def quantity(handle: str, x: str, y: str) -> tuple[float, float]:
            source = inputs.get((node_id, handle))
            return vector(source[0]) if source else (float(p[x]), float(p[y]))

        (x, y), (vx, vy), (ax, ay) = (quantity(*names) for names in [
            ("position", "x0", "y0"), ("velocity", "vx", "vy"), ("acceleration", "ax", "ay"),
        ])
        return AnalyticPath(p["duration"], lambda t: (x+vx*t+.5*ax*t*t, y+vy*t+.5*ay*t*t))
    if kind == "oscillation_path":
        omega = 2*math.pi*p["frequency"]
        return AnalyticPath(p["duration"], lambda t: (p["center_x"]+p["amplitude"]*math.cos(omega*t+p["phase"]), p["center_y"]))
    if kind == "spring_path":
        mass = parameters[inputs[node_id, "mass"][0]]["mass"]
        omega = math.sqrt(p["spring_constant"]/mass)
        return AnalyticPath(p["duration"], lambda t: (
            p["center_x"]+p["displacement"]*math.cos(omega*t)+(p["initial_velocity"]/omega)*math.sin(omega*t),
            p["center_y"],
        ))
    raise ValueError("This path needs native Manim evaluation.")
