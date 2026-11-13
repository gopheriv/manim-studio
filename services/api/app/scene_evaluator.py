"""Time-addressable geometry for the supported Cairo scene subset."""
from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import Field

from .analytic_motion import VALUE_KINDS, analytic_path
from .ir import AnimationSceneIR, IREvent
from .registry import ANALYTIC_PATH_KINDS as PATH_KINDS
from .registry import COMPONENT_BY_ID
from .schemas import StrictModel, preset_pixel_dimensions
from .temporal import event_end
from .verification.safe_expression import parse_expression

Point = tuple[float, float]
FramePlacement = Literal["hidden", "inside", "crossing", "outside"]
_FUNCTIONS = {name: getattr(math, name) for name in ("sin", "cos", "tan", "exp", "log", "sqrt")}
_FUNCTIONS["abs"] = abs
_SHAPES = {"circle", "dot", "ellipse", "square", "rectangle", "line", "polygon", "axes", "function_graph", "point_on_graph"}
_ACTIONS = {"shift", "move_to", "rotate", "scale", "fade_in", "fade_out", "motion_animate_style",
            "animate_tracker", "move_along_path", "wait"}
_VALUES = {"scalar_tracker"} | VALUE_KINDS


class EvaluationWarning(StrictModel):
    node_id: str = Field(alias="nodeId")
    operation: str
    category: Literal["stateful", "unsupported"]
    message: str


class EvaluatedObject(StrictModel):
    node_id: str = Field(alias="nodeId")
    paths: list[list[Point]]
    closed: bool
    position: Point
    transform: tuple[float, float, float, float, float, float]
    bounds: tuple[float, float, float, float]
    color: str
    fill_opacity: float = Field(alias="fillOpacity")
    stroke_opacity: float = Field(alias="strokeOpacity")
    visible: bool
    frame_placement: FramePlacement = Field(alias="framePlacement")


class EvaluatedScene(StrictModel):
    mode: Literal["approximate"] = "approximate"
    evaluator_version: Literal["1"] = Field(default="1", alias="evaluatorVersion")
    supported: bool
    time: float
    duration: float
    ir_digest: str = Field(alias="irDigest")
    frame_width: float = Field(alias="frameWidth")
    frame_height: float = Field(alias="frameHeight")
    background: str
    objects: list[EvaluatedObject]
    warnings: list[EvaluationWarning]


def _expression(tree: ast.Expression, values: dict[str, float]) -> float:
    def value(node: ast.expr) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.UnaryOp):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.Call):
            return _FUNCTIONS[node.func.id](value(node.args[0]))
        left, right = value(node.left), value(node.right)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Mod):
            return left % right
        return left ** right

    result = value(tree.body)
    if not isinstance(result, (int, float)) or not math.isfinite(result) or abs(result) > 10**6:
        raise ValueError("The expression exceeds approximate preview's finite coordinate range.")
    return float(result)


def _progress(start: float, duration: float, time: float, easing: str) -> float:
    alpha = max(0.0, min(1.0, float((Decimal(str(time)) - Decimal(str(start))) / Decimal(str(duration)))))
    if easing == "smooth":
        error = 1 / (1 + math.exp(5))
        return max(0.0, min(1.0, ((1 / (1 + math.exp(-10 * (alpha - .5)))) - error) / (1 - 2*error)))
    if easing == "ease_in_sine":
        return 1 - math.cos(alpha*math.pi/2)
    if easing == "ease_out_sine":
        return math.sin(alpha*math.pi/2)
    if easing == "ease_in_out_sine":
        return (1-math.cos(alpha*math.pi))/2
    return alpha


def _frame_placement(bounds: tuple[float, float, float, float], width: float, height: float,
                     visible: bool, opacity: float) -> FramePlacement:
    if not visible or opacity <= 0:
        return "hidden"
    left, bottom, right, top = bounds
    half_width, half_height = width / 2, height / 2
    if right < -half_width or left > half_width or top < -half_height or bottom > half_height:
        return "outside"
    if left < -half_width or right > half_width or bottom < -half_height or top > half_height:
        return "crossing"
    return "inside"


def _color(first: str, second: str, alpha: float) -> str:
    channels = [round(int(first[index:index+2], 16)*(1-alpha) + int(second[index:index+2], 16)*alpha)
                for index in (1, 3, 5)]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


@dataclass
class _Geometry:
    paths: list[list[Point]]
    closed: bool = False
    fill: float = 0
    stroke: float = 1
    color: str = "#58a6ff"
    affine: tuple[float, float, float, float, float, float] = (1, 0, 0, 1, 0, 0)

    def bounds(self) -> tuple[float, float, float, float]:
        points = [point for path in self.paths for point in path]
        x, y = zip(*points, strict=True)
        return min(x), min(y), max(x), max(y)

    def center(self) -> Point:
        left, bottom, right, top = self.bounds()
        return (left+right)/2, (bottom+top)/2

    def transform(self, matrix: tuple[float, float, float, float], offset: Point = (0, 0)) -> None:
        a, b, c, d = matrix
        ox, oy = offset
        old_a, old_b, old_c, old_d, old_x, old_y = self.affine
        self.affine = (
            a * old_a + b * old_c, a * old_b + b * old_d,
            c * old_a + d * old_c, c * old_b + d * old_d,
            a * old_x + b * old_y + ox, c * old_x + d * old_y + oy,
        )
        self.paths = [[(a*x+b*y+ox, c*x+d*y+oy) for x, y in path] for path in self.paths]


def evaluate_scene(ir: AnimationSceneIR, time: float) -> EvaluatedScene:
    nodes = {node.id: node for node in ir.nodes}
    kinds = {node.id: COMPONENT_BY_ID[node.component_id]["kind"] for node in ir.nodes}
    inputs = {(edge.target.node_id, edge.target.handle): edge.source.node_id for edge in ir.connections}
    warnings: list[EvaluationWarning] = []
    config = ir.config.model_dump()
    for node in ir.nodes:
        kind, p = kinds[node.id], node.parameters
        if node.behavior == "scene":
            fields = {"scene_configure_camera": ("frame_width", "frame_height"),
                      "scene_set_background": ("background",), "scene_set_frame_rate": ("frame_rate",),
                      "scene_configure_resolution": ("pixel_width", "pixel_height")}.get(kind, ())
            config.update({field: p[field] for field in fields})
        elif node.behavior == "animation" and kind not in _ACTIONS:
            stateful = kind.startswith("camera_") or "trace" in kind or kind in {"animation_succession", "animation_group", "animation_lagged_start"}
            warnings.append(EvaluationWarning(nodeId=node.id, operation=kind,
                category="stateful" if stateful else "unsupported",
                message=f"{COMPONENT_BY_ID[node.component_id]['name']} needs a Manim frame."))
        elif node.behavior == "object" and kind not in _SHAPES | _VALUES | PATH_KINDS:
            warnings.append(EvaluationWarning(nodeId=node.id, operation=kind,
                category="stateful" if kind.startswith("binding_") else "unsupported",
                message=f"{COMPONENT_BY_ID[node.component_id]['name']} needs a Manim frame."))
    live_axes = {inputs[node.id, "axes"] for node in ir.nodes if kinds[node.id] == "point_on_graph"}
    for event in ir.events:
        target = inputs.get((event.node_id, "object"))
        if target in live_axes and kinds[event.node_id] in {"shift", "move_to", "scale", "rotate"}:
            warnings.append(EvaluationWarning(nodeId=event.node_id, operation=kinds[event.node_id], category="stateful",
                                             message="Moving axes with live points need a Manim frame."))
        if kinds[event.node_id] == "move_along_path" and kinds[inputs[event.node_id, "path"]] not in PATH_KINDS:
            warnings.append(EvaluationWarning(nodeId=event.node_id, operation=kinds[event.node_id], category="unsupported",
                                             message="This path needs a Manim frame."))
        if target and kinds[target] == "point_on_graph":
            tracker = inputs[target, "tracker"]
            changing = [item for item in ir.events if kinds[item.node_id] == "animate_tracker"
                        and inputs[item.node_id, "tracker"] == tracker]
            if any(Decimal(str(item.start)) < event_end(event) and Decimal(str(event.start)) < event_end(item)
                   for item in changing):
                warnings.append(EvaluationWarning(nodeId=event.node_id, operation=kinds[event.node_id], category="stateful",
                                                 message="A live point animated with its tracker needs a Manim frame."))
    duration = float(max((event_end(event) for event in ir.events), default=Decimal(".2")))
    time = min(time, duration)
    pixel_width, pixel_height = preset_pixel_dimensions(config["quality"])
    if config["pixel_width"] is not None and config["pixel_height"] is not None:
        pixel_width, pixel_height = config["pixel_width"], config["pixel_height"]
    frame_width = config["frame_width"]
    # Cairo derives its scene height from the raster aspect ratio and frame width.
    frame_height = frame_width / (pixel_width / pixel_height)

    def result(objects: list[EvaluatedObject]) -> EvaluatedScene:
        return EvaluatedScene(supported=not warnings, time=time, duration=duration, irDigest=ir.digest(),
                              frameWidth=frame_width, frameHeight=frame_height,
                              background=config["background"], objects=objects, warnings=warnings)

    if warnings:
        return result([])
    events = sorted(ir.events, key=lambda event: (event.start, event.node_id))
    trackers = {node.id: float(node.parameters["value"]) for node in ir.nodes if kinds[node.id] == "scalar_tracker"}
    for event in events:
        if event.start <= time and kinds[event.node_id] == "animate_tracker":
            source = inputs[event.node_id, "tracker"]
            target = nodes[event.node_id].parameters["target_value"]
            alpha = _progress(event.start, event.duration, time, event.easing)
            trackers[source] += (target - trackers[source])*alpha

    def coordinates(axes_id: str, x: float, y: float) -> Point:
        p = nodes[axes_id].parameters
        sx, sy = p["x_length"]/(p["x_max"]-p["x_min"]), p["y_length"]/(p["y_max"]-p["y_min"])
        return (x-(p["x_max"]+p["x_min"])/2)*sx, (y-(p["y_max"]+p["y_min"])/2)*sy

    geometry: dict[str, _Geometry] = {}
    for node in ir.nodes:
        kind, p = kinds[node.id], node.parameters
        if kind not in _SHAPES | PATH_KINDS:
            continue
        try:
            closed = True
            fill = 0
            if kind in PATH_KINDS:
                model = analytic_path(ir, node.id)
                closed = False
                paths = [[model.position(model.duration*i/128) for i in range(129)]]
            elif kind in {"circle", "dot", "ellipse", "point_on_graph"}:
                cx, cy = (p["x"], p["y"]) if kind == "dot" else (0, 0)
                if kind == "point_on_graph":
                    x = trackers[inputs[node.id, "tracker"]]
                    y = _expression(parse_expression(p["expression"], {"x"}), {"x": x})
                    cx, cy = coordinates(inputs[node.id, "axes"], x, y)
                rx, ry = (p["width"]/2, p["height"]/2) if kind == "ellipse" else (p["radius"], p["radius"])
                paths = [[(cx+rx*math.cos(i*math.pi/32), cy+ry*math.sin(i*math.pi/32)) for i in range(64)]]
                fill = 1 if kind in {"dot", "point_on_graph"} else 0
            elif kind in {"square", "rectangle"}:
                w, h = (p["side"], p["side"]) if kind == "square" else (p["width"], p["height"])
                paths = [[(-w/2,-h/2), (w/2,-h/2), (w/2,h/2), (-w/2,h/2)]]
            elif kind == "polygon":
                paths = [[tuple(point) for point in p["vertices"]]]
            elif kind == "line":
                closed = False
                paths = [[tuple(p["start"]), tuple(p["end"])]]
            elif kind == "axes":
                closed = False
                paths = [[coordinates(node.id, p["x_min"], 0), coordinates(node.id, p["x_max"], 0)],
                         [coordinates(node.id, 0, p["y_min"]), coordinates(node.id, 0, p["y_max"])]]
            else:
                axes = inputs.get((node.id, "axes"))
                if axes is None:
                    raise ValueError("Function Graph needs explicit axes for approximate preview.")
                tree = parse_expression(p["expression"], {"x"})
                closed = False
                paths = [[coordinates(axes, x, _expression(tree, {"x": x}))
                          for x in (p["x_min"]+(p["x_max"]-p["x_min"])*i/128 for i in range(129))]]
            geometry[node.id] = _Geometry(paths, closed, fill=fill, color=p["color"])
        except (ValueError, ArithmeticError, KeyError) as error:
            warnings.append(EvaluationWarning(nodeId=node.id, operation=kind, category="unsupported", message=str(error)))
    if warnings:
        return result([])
    primary_events: dict[str, list[IREvent]] = {}
    for event in events:
        target = inputs.get((event.node_id, "object"))
        if target:
            primary_events.setdefault(target, []).append(event)
    for node_id, kind in kinds.items():
        if kind in PATH_KINDS:
            moving = [event for event in events if kinds[event.node_id] == "move_along_path"
                      and inputs[event.node_id, "path"] == node_id]
            changing = primary_events.get(node_id, [])
            if moving and any(kinds[event.node_id] in {"shift", "move_to", "rotate", "scale"} for event in changing):
                warnings.append(EvaluationWarning(nodeId=node_id, operation=kind, category="stateful",
                                                 message="Transformed motion paths need a Manim frame."))
    objects = []
    for node_id, shape in geometry.items():
        actions = primary_events.get(node_id, [])
        visible = bool(actions) and kinds[actions[0].node_id] != "fade_in"
        for event in actions:
            if time < event.start:
                continue
            kind, p = kinds[event.node_id], nodes[event.node_id].parameters
            alpha = _progress(event.start, event.duration, time, event.easing)
            if kinds[node_id] == "point_on_graph" and kind not in {"fade_in", "fade_out"}:
                warnings.append(EvaluationWarning(nodeId=event.node_id, operation=kind, category="stateful",
                                                 message="Transforms on a live point need a Manim frame."))
                continue
            if kind in {"shift", "move_to"}:
                x, y = (0, 0) if kind == "shift" else shape.center()
                shape.transform((1,0,0,1), ((p["x"]-x)*alpha, (p["y"]-y)*alpha))
            elif kind == "move_along_path":
                model = analytic_path(ir, inputs[event.node_id, "path"])
                px, py = model.position(alpha*model.duration)
                x, y = shape.center()
                shape.transform((1,0,0,1), (px-x, py-y))
            elif kind in {"scale", "rotate"}:
                x, y = shape.center()
                if kind == "scale":
                    factor = 1+(p["factor"]-1)*alpha
                    matrix = (factor,0,0,factor)
                else:
                    angle = p["angle"]*alpha
                    cosine, sine = math.cos(angle), math.sin(angle)
                    matrix = (cosine,-sine,sine,cosine)
                a,b,c,d = matrix
                shape.transform(matrix, (x-a*x-b*y, y-c*x-d*y))
            elif kind == "fade_in":
                visible = True
                shape.stroke, shape.fill = alpha, shape.fill*alpha
            elif kind == "fade_out":
                visible = alpha < 1
                if visible:
                    shape.stroke *= 1-alpha
                    shape.fill *= 1-alpha
            elif kind == "motion_animate_style":
                shape.color = _color(shape.color, p["color"], alpha)
                shape.fill += (p["fill_opacity"]-shape.fill)*alpha
        bounds = shape.bounds()
        if not all(math.isfinite(value) and abs(value) <= 10**9 for value in bounds):
            warnings.append(EvaluationWarning(nodeId=node_id, operation=kinds[node_id], category="unsupported",
                                             message="Geometry exceeds approximate preview's coordinate range."))
        placement = _frame_placement(bounds, frame_width, frame_height, visible, max(shape.fill, shape.stroke))
        objects.append(EvaluatedObject(nodeId=node_id, paths=shape.paths, closed=shape.closed, bounds=bounds,
                                      position=shape.center(), transform=shape.affine, color=shape.color, fillOpacity=shape.fill,
                                      strokeOpacity=shape.stroke, visible=visible, framePlacement=placement))
    return result([] if warnings else objects)
