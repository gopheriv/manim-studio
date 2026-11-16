"""Python-source emit primitives shared by every catalog compiler family (no catalog imports)."""
from __future__ import annotations

FOLLOW_PREAMBLE = r'''
def _follow_until_shown(mobject, anchor):
    # Blocks positioned from another object (a label beside a point, a tangent on a graph) are built when the
    # scene starts. Until they are introduced they follow their anchor, so moving the anchor first still
    # draws them in place. Once in the scene they are ordinary objects, so moving both later is not doubled.
    reference = [anchor.get_center().copy()]

    def follow(moved):
        mobject.shift(moved.get_center() - reference[0])
        reference[0] = moved.get_center().copy()

    def stop_following(_mobject):
        anchor.remove_updater(follow)
        mobject.remove_updater(stop_following)

    anchor.add_updater(follow)
    mobject.add_updater(stop_following)
    return mobject
'''
# Object kinds whose emitted code calls _follow_until_shown.
FOLLOWING_KINDS = frozenset({"plot_tangent_at_x", "text_point_label", "text_coordinate_label"})

from collections.abc import Callable
from typing import Any


def _num(value: float | int) -> str:
    return repr(float(value))


def _vector(point: list[float] | tuple[float, float]) -> str:
    return f"np.array([{_num(point[0])}, {_num(point[1])}, 0.0])"


def _color(value: str) -> str:
    return f"ManimColor({value!r})"


def _var(node_id: str) -> str:
    if node_id.isascii() and node_id.isalnum():
        return f"obj_{node_id}"
    encoded = "".join(
        char if char.isascii() and char.isalnum()
        else "_u_" if char == "_"
        else f"_x{ord(char):x}_"
        for char in node_id
    )
    return f"obj_{encoded}"


def _input_id(inputs: dict[str, str | list[str]], key: str) -> str:
    value = inputs[key]
    return value[0] if isinstance(value, list) else value


def _direction(name: str) -> str:
    return {
        "right": "RIGHT", "left": "LEFT", "up": "UP", "down": "DOWN",
        "upper_right": "UR", "upper_left": "UL", "lower_right": "DR", "lower_left": "DL",
    }[name]


ObjectEmitter = Callable[[dict[str, Any], dict[str, str | list[str]]], str]

