"""Python-source emit primitives shared by every catalog compiler family (no catalog imports)."""
from __future__ import annotations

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

