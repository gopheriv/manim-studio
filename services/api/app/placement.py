"""Where an author puts a free 2D block: one contract for every block, on top of the block's own parameters.

The pivot is a point of the block as it is built. The block is sized and turned around it, and then the pivot goes to
the position. Blocks that belong to another block or to a 3D scene have no placement: their place is part of the
mathematics, so they are moved through their own parameters."""
from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from .schemas import Placement2D

PIVOTS = {
    "center": (0, 0), "left": (-1, 0), "right": (1, 0), "top": (0, 1), "bottom": (0, -1),
    "top_left": (-1, 1), "top_right": (1, 1), "bottom_left": (-1, -1), "bottom_right": (1, -1),
}

PLACE_PREAMBLE = r'''
def _place(mobject, position, rotation, scale, pivot):
    point = mobject.get_corner(np.array(pivot))
    if scale != 1:
        mobject.scale(scale, about_point=point)
    if rotation:
        mobject.rotate(rotation * DEGREES, about_point=point)
    if position is not None:
        mobject.shift(np.array([position[0], position[1], point[2]]) - point)
    return mobject
'''


def can_be_placed(component: dict[str, Any], connected: Iterable[str] = ()) -> bool:
    """`connected` are the inputs in use: a graph on axes belongs to the axes, one without can go anywhere."""
    from .catalog.capabilities import all_capabilities

    if all_capabilities()[component["id"]]["placement"] != "free":
        return False
    ports = {port["id"]: port["type"] for port in component["inputs"]}
    return all(ports.get(handle) not in {"mobject", "axes"} for handle in connected)


def placed_expression(expression: str, placement: Placement2D) -> str:
    position = "None" if placement.position is None else f"({placement.position[0]!r}, {placement.position[1]!r})"
    pivot = PIVOTS[placement.pivot]
    return f"_place({expression}, {position}, {placement.rotation!r}, {placement.scale!r}, ({pivot[0]}, {pivot[1]}, 0))"


def pivot_of(placement: Placement2D | None, bounds: tuple[float, float, float, float]) -> tuple[float, float]:
    """Where the pivot of a block with these bounds is before any animation."""
    if placement is not None and placement.position is not None:
        return placement.position
    left, bottom, right, top = bounds
    side, rise = PIVOTS[placement.pivot if placement else "center"]
    return (left + right) / 2 + side * (right - left) / 2, (bottom + top) / 2 + rise * (top - bottom) / 2


def placement_affine(placement: Placement2D, bounds: tuple[float, float, float, float]) -> tuple[float, float, float, float, float, float]:
    """The same step as `_place`, as [a, b, c, d, tx, ty] for points of a block with these bounds."""
    x, y = pivot_of(placement.model_copy(update={"position": None}), bounds)
    angle = math.radians(placement.rotation)
    a, b = placement.scale * math.cos(angle), -placement.scale * math.sin(angle)
    c, d = -b, a
    to_x, to_y = placement.position or (x, y)
    return a, b, c, d, to_x - (a * x + b * y), to_y - (c * x + d * y)
