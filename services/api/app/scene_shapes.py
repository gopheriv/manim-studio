"""The shape of every block Fast geometry can draw, before any animation.

Each function in `_DRAW` sets the paths and the look of one kind of block, the way its ManimCE counterpart does. A block that
cannot be drawn raises ValueError with the sentence the author reads."""
from __future__ import annotations

import math
from bisect import bisect_right
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from .analytic_motion import VALUE_KINDS, analytic_path
from .expression_values import bounded_value, expression_value, parse_expression
from .ir import AnimationSceneIR
from .path_geometry import (
    Affine,
    Bounds,
    Point,
    arc_points,
    arrow_paths,
    axis_marks,
    axis_paths,
    beside_bounds,
    box_path,
    brace_paths,
    circle_points,
    dashed_line_paths,
    matrix_paths,
    move_point,
    point_and_tangent_at_proportion,
    text_dimensions,
)
from .placement import can_be_placed, pivot_of, placement_affine
from .registry import ANALYTIC_PATH_KINDS as PATH_KINDS
from .registry import COMPONENT_BY_ID
from .shape_geometry import DERIVED_SHAPES, derived_shape
from .spatial_geometry import SPATIAL_SHAPES, Camera, spatial_look, spatial_model

ObjectFidelity = Literal["exact", "approximate", "frozen", "unavailable"]

_TRACKER_KINDS = {"scalar_tracker", "binding_tracker_expression"}
DATA_VALUE_KINDS = (
    _TRACKER_KINDS
    | VALUE_KINDS
    | {"algebra_vector_value", "algebra_matrix_value", "mechanics_net_force"}
)
APPROXIMATE_SHAPES = {
    "text",
    "formula",
    "math_terms",
    "text_decimal_number",
    "binding_decimal_readout",
    "text_highlight_term",
    "text_title",
    "text_point_label",
    "text_coordinate_label",
    "matrix",
    "algebra_matrix_inverse",
    "mechanics_force_diagram",
    "mechanics_quantity_arrow",
    "network_graph",
    "network_breadth_first",
}
LIVE_AXES_DEPENDENTS = {
    "point_on_graph",
    "reactive_secant",
    "binding_riemann_rectangles",
    "binding_area_under_curve",
    "binding_parametric_point",
}


@dataclass
class Geometry:
    paths: list[list[Point]]
    closed: bool = False
    fill: float = 0.0
    stroke: float = 1.0
    color: str = "#58a6ff"
    affine: Affine = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    fidelity: ObjectFidelity = "exact"
    # How the block looks when no animation is changing it; taken from fill and stroke when not given.
    base_fill: float = None  # type: ignore[assignment]
    base_stroke: float = None  # type: ignore[assignment]
    term_boxes: list[Bounds] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    placement: Affine | None = None
    pivot: Point | None = None
    visible: bool = False

    def __post_init__(self) -> None:
        if self.base_fill is None:
            self.base_fill = self.fill
        if self.base_stroke is None:
            self.base_stroke = self.stroke

    def clone(self) -> Geometry:
        return Geometry(
            paths=[[pt for pt in path] for path in self.paths],
            closed=self.closed,
            fill=self.fill,
            stroke=self.stroke,
            color=self.color,
            affine=self.affine,
            fidelity=self.fidelity,
            base_fill=self.base_fill,
            base_stroke=self.base_stroke,
            term_boxes=list(self.term_boxes) if self.term_boxes is not None else None,
            metadata=dict(self.metadata),
            placement=self.placement,
            pivot=self.pivot,
        )

    def bounds(self) -> Bounds:
        points = [point for path in self.paths for point in path]
        if not points:
            return (0.0, 0.0, 0.0, 0.0)
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        return min(xs), min(ys), max(xs), max(ys)

    def place(self, matrix: Affine) -> None:
        """The author's placement, before any animation. It is kept apart from what animations do to the block."""
        self.paths = [[move_point(matrix, point) for point in path] for path in self.paths]
        self.placement = matrix
        if self.term_boxes is not None:
            boxes = [[move_point(matrix, corner) for corner in box_path(*box)] for box in self.term_boxes]
            self.term_boxes = [(min(p[0] for p in box), min(p[1] for p in box), max(p[0] for p in box), max(p[1] for p in box))
                               for box in boxes]
        if "vertices" in self.metadata:
            self.metadata["vertices"] = {key: move_point(matrix, point) for key, point in self.metadata["vertices"].items()}

    def placed_affine(self) -> Affine:
        """From the block's own coordinates to the scene: its placement, then its animations."""
        a, b, c, d, x, y = self.affine
        if self.placement is None:
            return self.affine
        e, f, g, h, u, v = self.placement
        return a * e + b * g, a * f + b * h, c * e + d * g, c * f + d * h, a * u + b * v + x, c * u + d * v + y

    def center(self) -> Point:
        left, bottom, right, top = self.bounds()
        return (left + right) / 2.0, (bottom + top) / 2.0

    def transform(self, matrix: tuple[float, float, float, float], offset: Point = (0.0, 0.0), depth: float = 1.0) -> None:
        """`depth` is the scaling of the third dimension, which a flat block does not have."""
        a, b, c, d = matrix
        ox, oy = offset
        old_a, old_b, old_c, old_d, old_x, old_y = self.affine
        self.affine = (
            a * old_a + b * old_c,
            a * old_b + b * old_d,
            c * old_a + d * old_c,
            c * old_b + d * old_d,
            a * old_x + b * old_y + ox,
            c * old_x + d * old_y + oy,
        )
        self.paths = [[(a * x + b * y + ox, c * x + d * y + oy) for x, y in path] for path in self.paths]

    def seen_center(self) -> Point:
        return self.center()


@dataclass
class Spatial(Geometry):
    """A 3D block. Animations move its model; `paths` is always the model as the camera shows it."""

    model: list[list[tuple[float, float, float]]] = field(default_factory=list)
    camera: Camera = field(default_factory=Camera)

    def __post_init__(self) -> None:
        super().__post_init__()
        self.paths = self.camera.project(self.model)

    def clone(self) -> Spatial:
        copy = replace(self, model=[list(line) for line in self.model], metadata=dict(self.metadata))
        copy.paths = [list(path) for path in self.paths]
        return copy

    def center(self) -> Point:
        points = [point for line in self.model for point in line]
        xs, ys = [point[0] for point in points], [point[1] for point in points]
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    def seen_center(self) -> Point:
        left, bottom, right, top = self.bounds()
        return (left + right) / 2, (bottom + top) / 2

    def transform(self, matrix: tuple[float, float, float, float], offset: Point = (0.0, 0.0), depth: float = 1.0) -> None:
        a, b, c, d = matrix
        ox, oy = offset
        heights = [point[2] for line in self.model for point in line]
        middle = (min(heights) + max(heights)) / 2
        self.model = [[(a * x + b * y + ox, c * x + d * y + oy, middle + (z - middle) * depth) for x, y, z in line] for line in self.model]
        self.paths = self.camera.project(self.model)


class Blocks:
    """The blocks of one scene at one moment: what a block may ask about the others while its shape is worked out."""

    def __init__(self, ir: AnimationSceneIR) -> None:
        self.ir = ir
        self.nodes = {node.id: node for node in ir.nodes}
        self.kinds = {node.id: COMPONENT_BY_ID[node.component_id]["kind"] for node in ir.nodes}
        self.inputs: dict[tuple[str, str], list[str]] = {}
        for edge in sorted(ir.connections, key=lambda item: (item.target.node_id, item.target.handle, item.order)):
            self.inputs.setdefault((edge.target.node_id, edge.target.handle), []).append(edge.source.node_id)
        self.trackers: dict[str, float] = {}
        self.vectors: dict[str, Point] = {}
        self.matrices: dict[str, list[list[float]]] = {}
        self.geometry: dict[str, Geometry] = {}

    def first_input(self, node_id: str, handle: str) -> str | None:
        items = self.inputs.get((node_id, handle))
        return items[0] if items else None

    def sources(self, node_id: str) -> dict[str, list[str]]:
        return {handle: ids for (owner, handle), ids in self.inputs.items() if owner == node_id}

    def name(self, node_id: str) -> str:
        return COMPONENT_BY_ID[self.nodes[node_id].component_id]["name"]

    def described(self, node_id: str) -> dict[str, Any]:
        """A 3D block with the blocks it is made from, for spatial_model."""
        return {"parameters": self.nodes[node_id].parameters,
                "related": {handle: self.described(ids[0]) for handle, ids in self.sources(node_id).items()}}

    def coordinates(self, axes_id: str | None, x: float, y: float) -> Point:
        if axes_id is None:
            return x, y
        p = self.nodes[axes_id].parameters
        sx = float(p["x_length"]) / (float(p["x_max"]) - float(p["x_min"]))
        sy = float(p["y_length"]) / (float(p["y_max"]) - float(p["y_min"]))
        at = (x - (float(p["x_max"]) + float(p["x_min"])) / 2.0) * sx, (y - (float(p["y_max"]) + float(p["y_min"])) / 2.0) * sy
        placed = self.geometry[axes_id].placement if axes_id in self.geometry else None
        if placed is None:
            return at
        return placed[0] * at[0] + placed[1] * at[1] + placed[4], placed[2] * at[0] + placed[3] * at[1] + placed[5]

    def work_out_values(self, ordered_ids: list[str]) -> None:
        """The vectors and matrices that other blocks draw or calculate with."""
        masses: dict[str, float] = {}
        self.matrices: dict[str, list[list[float]]] = {}
        masses: dict[str, float] = {}
        for node_id in ordered_ids:
            kind, p = self.kinds[node_id], self.nodes[node_id].parameters
            if kind in {"position_value", "velocity_value", "acceleration_value", "force_vector"}:
                self.vectors[node_id] = (float(p["x"]), float(p["y"]))
            elif kind == "gravity_vector":
                self.vectors[node_id] = (0.0, -float(p["g"]))
            elif kind == "mass_value":
                masses[node_id] = float(p["mass"])
            elif kind == "force_to_acceleration":
                force_id = self.first_input(node_id, "force")
                mass_id = self.first_input(node_id, "mass")
                if force_id in self.vectors and mass_id in masses and abs(masses[mass_id]) > 1e-12:
                    fx, fy = self.vectors[force_id]
                    mass = masses[mass_id]
                    self.vectors[node_id] = (fx / mass, fy / mass)
            elif kind == "algebra_vector_value":
                coords = p["coordinates"]
                self.vectors[node_id] = (float(coords[0]), float(coords[1]))
            elif kind == "algebra_matrix_value":
                self.matrices[node_id] = [[float(v) for v in row] for row in p["entries"]]
            elif kind == "mechanics_net_force":
                forces = [self.vectors[fid] for fid in self.inputs.get((node_id, "forces"), ()) if fid in self.vectors]
                self.vectors[node_id] = (sum(f[0] for f in forces), sum(f[1] for f in forces))

    def draw(self, node_id: str, camera: Camera, half_frame: Point) -> None:
        """Works out one block. The blocks it is made of have been drawn before it."""
        kind, p, sources = self.kinds[node_id], self.nodes[node_id].parameters, self.sources(node_id)
        if kind in SPATIAL_SHAPES:
            color, fill, stroke, closed = spatial_look(kind, p)
            self.geometry[node_id] = Spatial(paths=[], closed=closed, fill=fill, stroke=stroke, color=color, fidelity="approximate",
                                             model=spatial_model(kind, self.described(node_id)), camera=camera)
            return
        if any(isinstance(self.geometry.get(source), Spatial) for ids in sources.values() for source in ids):
            if kind != "group":
                raise ValueError(f"{self.name(node_id)} on a 3D object needs a Manim frame.")
            members = [self.geometry[source] for source in sources.get("objects", ()) if source in self.geometry]
            self.geometry[node_id] = _group_in_space(members, camera)
            return
        shape = Geometry(paths=[], closed=True, color=str(p.get("color", "#58a6ff")),
                         fidelity="approximate" if kind in APPROXIMATE_SHAPES else "exact")
        if kind in DERIVED_SHAPES:
            derived = derived_shape(kind, p, {
                handle: [self.geometry[source] for source in ids if source in self.geometry] for handle, ids in sources.items()
            }, half_frame)
            if derived is None:
                raise ValueError(f"{self.name(node_id)} needs an object that Fast geometry can draw.")
            shape.paths, shape.closed, shape.fill, shape.stroke = derived.paths, derived.closed, derived.fill, derived.stroke
            shape.metadata, shape.color, shape.fidelity = derived.metadata, derived.color or shape.color, derived.fidelity
        elif kind in PATH_KINDS:
            motion = analytic_path(self.ir, node_id)
            shape.closed = False
            shape.paths = [[motion.position(motion.duration * i / 128) for i in range(129)]]
        elif kind in _DRAW:
            _DRAW[kind](self, node_id, kind, p, shape)
        else:
            raise ValueError(f"{self.name(node_id)} needs a Manim frame.")
        shape.base_fill, shape.base_stroke = shape.fill, shape.stroke
        self.geometry[node_id] = shape
        if can_be_placed(COMPONENT_BY_ID[self.nodes[node_id].component_id], list(sources)):
            placement, box = self.nodes[node_id].placement, shape.bounds()
            shape.pivot = pivot_of(placement, box)
            if placement is not None:
                shape.place(placement_affine(placement, box))


def _group_in_space(members: list[Geometry], camera: Camera) -> Spatial:
    return Spatial(
        paths=[], stroke=min(member.stroke for member in members), color=members[0].color, fidelity="approximate", camera=camera,
        model=[line for member in members for line in (
            member.model if isinstance(member, Spatial) else [[(x, y, 0.0) for x, y in path] for path in member.paths])])


def _without_axes(x: float, y: float, x_min: float, x_max: float) -> Point:
    sx = 12.0 / max(x_max - x_min, 1e-6)
    sy = 6.0 / 12.0
    return (x - (x_max + x_min) / 2.0) * sx, (y - 2.0) * sy


def invert_matrix(entries: list[list[float]]) -> list[list[float]]:
    n = len(entries)
    if n == 0 or any(len(row) != n for row in entries):
        raise ValueError("Matrix must be square to invert.")
    aug = [[float(entries[r][c]) for c in range(n)] + [1.0 if r == c else 0.0 for c in range(n)] for r in range(n)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("Matrix is singular and cannot be inverted.")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        scale = aug[col][col]
        aug[col] = [val / scale for val in aug[col]]
        for r in range(n):
            if r != col:
                factor = aug[r][col]
                aug[r] = [aug[r][k] - factor * aug[col][k] for k in range(2 * n)]
    return [row[n:] for row in aug]


def _round(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    cx, cy = (float(p["x"]), float(p["y"])) if kind == "dot" else (0.0, 0.0)
    if kind == "point_on_graph":
        tracker_id = blocks.first_input(node_id, "tracker")
        axes_id = blocks.first_input(node_id, "axes")
        if tracker_id not in blocks.trackers or axes_id not in blocks.nodes:
            raise ValueError("Point on Graph requires connected axes and tracker.")
        x_val = blocks.trackers[tracker_id]
        y_val = expression_value(parse_expression(p["expression"], {"x"}), {"x": x_val})
        cx, cy = blocks.coordinates(axes_id, x_val, y_val)
    rx, ry = (float(p["width"]) / 2.0, float(p["height"]) / 2.0) if kind == "ellipse" else (float(p["radius"]), float(p["radius"]))
    shape.paths = [circle_points(cx, cy, rx, ry, segments=64)]
    shape.fill = 1.0 if kind in {"dot", "point_on_graph"} else 0.0


def _parametric_point(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    tracker_id = blocks.first_input(node_id, "tracker")
    axes_id = blocks.first_input(node_id, "axes")
    if tracker_id not in blocks.trackers:
        raise ValueError("Parametric Point requires a connected tracker.")
    t_val = blocks.trackers[tracker_id]
    x_val = bounded_value(parse_expression(p["x_expression"], {"t"}), {"t": t_val})
    y_val = bounded_value(parse_expression(p["y_expression"], {"t"}), {"t": t_val})
    cx, cy = blocks.coordinates(axes_id, x_val, y_val) if axes_id in blocks.nodes else (x_val, y_val)
    r = float(p["radius"])
    shape.paths = [circle_points(cx, cy, r, r, segments=64)]
    shape.fill = 1.0


def _box(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    w, h = (float(p["side"]), float(p["side"])) if kind == "square" else (float(p["width"]), float(p["height"]))
    shape.paths = [box_path(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0)]


def _triangle(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    s = float(p["size"]) / 2.0
    shape.paths = [[(0.0, s), (-s * math.sqrt(3.0) / 2.0, -s / 2.0), (s * math.sqrt(3.0) / 2.0, -s / 2.0)]]


def _regular_polygon(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    sides = int(p["sides"])
    r = float(p["radius"])
    start_angle = math.pi / 2.0 if sides % 2 == 1 else 0.0
    shape.paths = [[(r * math.cos(start_angle + 2 * math.pi * i / sides),
                     r * math.sin(start_angle + 2 * math.pi * i / sides)) for i in range(sides)]]


def _star(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    pts_n = int(p["points"])
    r_out, r_in = float(p["outer_radius"]), float(p["inner_radius"])
    verts: list[Point] = []
    for i in range(2 * pts_n):
        angle = math.pi / 2.0 + math.pi * i / pts_n
        r = r_out if i % 2 == 0 else r_in
        verts.append((r * math.cos(angle), r * math.sin(angle)))
    shape.paths = [verts]


def _polygon(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.paths = [[(float(pt[0]), float(pt[1])) for pt in p["vertices"]]]


def _line(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.paths = [[(float(p["start"][0]), float(p["start"][1])), (float(p["end"][0]), float(p["end"][1]))]]


def _dashed_line(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.paths = dashed_line_paths(
        (float(p["start"][0]), float(p["start"][1])),
        (float(p["end"][0]), float(p["end"][1])),
        float(p["dash_length"]),
    )


def _arrow(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.paths = arrow_paths(
        (float(p["start"][0]), float(p["start"][1])),
        (float(p["end"][0]), float(p["end"][1])),
        double=(kind == "double_arrow"),
    )


def _vector(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.paths = arrow_paths((0.0, 0.0), (float(p["x"]), float(p["y"])))


def _arc(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.paths = [arc_points(float(p["radius"]), float(p["start_angle"]), float(p["angle"]))]


def _sector(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.fill = float(p["fill_opacity"])
    arc_pts = arc_points(float(p["radius"]), float(p["start_angle"]), float(p["angle"]))
    shape.paths = [[(0.0, 0.0), *arc_pts]]


def _annulus(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    r_in, r_out = float(p["inner_radius"]), float(p["outer_radius"])
    if r_in >= r_out:
        raise ValueError("Annulus inner radius must be smaller than outer radius.")
    shape.fill = float(p["fill_opacity"])
    shape.paths = [circle_points(0.0, 0.0, r_out, r_out, 64), circle_points(0.0, 0.0, r_in, r_in, 64, reverse=True)]


def _annular_sector(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    r_in, r_out = float(p["inner_radius"]), float(p["outer_radius"])
    if r_in >= r_out:
        raise ValueError("Annular sector inner radius must be smaller than outer radius.")
    shape.fill = float(p["fill_opacity"])
    outer = arc_points(r_out, float(p["start_angle"]), float(p["angle"]))
    inner = list(reversed(arc_points(r_in, float(p["start_angle"]), float(p["angle"]))))
    shape.paths = [[*outer, *inner]]


def _axes(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    x_min, x_max = float(p["x_min"]), float(p["x_max"])
    y_min, y_max = float(p["y_min"]), float(p["y_max"])
    shape.paths = [
        *axis_paths(
            blocks.coordinates(node_id, x_min, 0.0), blocks.coordinates(node_id, x_max, 0.0),
            [blocks.coordinates(node_id, value, 0.0) for value in axis_marks(x_min, x_max)],
        ),
        *axis_paths(
            blocks.coordinates(node_id, 0.0, y_min), blocks.coordinates(node_id, 0.0, y_max),
            [blocks.coordinates(node_id, 0.0, value) for value in axis_marks(y_min, y_max)],
        ),
    ]


def _number_plane(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.stroke = 0.75
    x_min, x_max = float(p["x_min"]), float(p["x_max"])
    y_min, y_max = float(p["y_min"]), float(p["y_max"])
    x_step = max(1, int(math.ceil((x_max - x_min) / 40.0)))
    y_step = max(1, int(math.ceil((y_max - y_min) / 40.0)))
    shape.paths = []
    for ix in range(math.ceil(x_min), math.floor(x_max) + 1, x_step):
        shape.paths.append([blocks.coordinates(node_id, float(ix), y_min), blocks.coordinates(node_id, float(ix), y_max)])
    for iy in range(math.ceil(y_min), math.floor(y_max) + 1, y_step):
        shape.paths.append([blocks.coordinates(node_id, x_min, float(iy)), blocks.coordinates(node_id, x_max, float(iy))])
    if not shape.paths:
        shape.paths = [
            [blocks.coordinates(node_id, x_min, 0.0), blocks.coordinates(node_id, x_max, 0.0)],
            [blocks.coordinates(node_id, 0.0, y_min), blocks.coordinates(node_id, 0.0, y_max)],
        ]


def _function_graph(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    tree = parse_expression(p["expression"], {"x"})
    x_min, x_max = float(p["x_min"]), float(p["x_max"])
    gaps = sorted({float(at) for at in p.get("discontinuities", []) if x_min <= float(at) <= x_max})
    intervals: list[tuple[float, float]] = []
    if gaps:
        bounds_pts = sorted({x_min, x_max, *gaps})
        dt = min(0.001, min(b - a for a, b in zip(bounds_pts, bounds_pts[1:], strict=False)) / 4.0)
        for a, b in zip(bounds_pts, bounds_pts[1:], strict=False):
            lo_x = a + dt if a in gaps else a
            hi_x = b - dt if b in gaps else b
            if hi_x > lo_x:
                intervals.append((lo_x, hi_x))
    else:
        intervals.append((x_min, x_max))
    shape.closed = False
    shape.paths = []
    for lo_x, hi_x in intervals:
        samples = max(16, int(round(128 * (hi_x - lo_x) / max(x_max - x_min, 1e-6))))
        sub: list[Point] = []
        for i in range(samples + 1):
            x_val = lo_x + (hi_x - lo_x) * i / samples
            y_val = expression_value(tree, {"x": x_val})
            pt = blocks.coordinates(axes_id, x_val, y_val) if axes_id in blocks.nodes else _without_axes(x_val, y_val, x_min, x_max)
            sub.append(pt)
        shape.paths.append(sub)


def _tangent_line(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    graph_id = blocks.first_input(node_id, "graph")
    if graph_id not in blocks.geometry:
        raise ValueError("Tangent Line requires a supported graph input.")
    g = blocks.geometry[graph_id]
    pt, unit = point_and_tangent_at_proportion(g.paths, g.closed, float(p["alpha"]))
    half = float(p["length"]) / 2.0
    shape.closed = False
    shape.paths = [[(pt[0] - half * unit[0], pt[1] - half * unit[1]), (pt[0] + half * unit[0], pt[1] + half * unit[1])]]


def _tangent_at_x(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    graph_id = blocks.first_input(node_id, "graph")
    axes_id = blocks.first_input(node_id, "axes")
    if graph_id not in blocks.nodes or axes_id not in blocks.nodes:
        raise ValueError("Tangent at X requires connected graph and axes.")
    tree = parse_expression(blocks.nodes[graph_id].parameters["expression"], {"x"})
    x0 = float(p["at_x"])
    hw = float(p["half_width"])
    y0 = expression_value(tree, {"x": x0})
    slope = (expression_value(tree, {"x": x0 + 1e-5}) - expression_value(tree, {"x": x0 - 1e-5})) / 2e-5
    shape.closed = False
    shape.paths = [[blocks.coordinates(axes_id, x0 - hw, y0 - slope * hw), blocks.coordinates(axes_id, x0 + hw, y0 + slope * hw)]]


def _reactive_secant(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    tracker_id = blocks.first_input(node_id, "tracker")
    if axes_id not in blocks.nodes or tracker_id not in blocks.trackers:
        raise ValueError("Secant Line requires connected axes and tracker.")
    tree = parse_expression(p["expression"], {"x"})
    x0 = blocks.trackers[tracker_id]
    x1 = x0 + float(p["delta"])
    y0 = expression_value(tree, {"x": x0})
    y1 = expression_value(tree, {"x": x1})
    shape.closed = False
    shape.paths = [[blocks.coordinates(axes_id, x0, y0), blocks.coordinates(axes_id, x1, y1)]]


def _riemann_rectangles(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    if axes_id not in blocks.nodes:
        raise ValueError("Riemann Rectangles requires connected axes.")
    tree = parse_expression(p["expression"], {"x"})
    left_x, right_x, dx = float(p["left"]), float(p["right"]), float(p["dx"])
    sample_mode = str(p.get("sample", "left"))
    shape.fill = 0.6
    shape.paths = []
    cur = left_x
    guard = 0
    while cur < right_x - 1e-9 and guard < 200:
        nxt = min(right_x, cur + dx)
        sx = cur if sample_mode == "left" else (nxt if sample_mode == "right" else (cur + nxt) / 2.0)
        y_val = expression_value(tree, {"x": sx})
        shape.paths.append([
            blocks.coordinates(axes_id, cur, 0.0),
            blocks.coordinates(axes_id, nxt, 0.0),
            blocks.coordinates(axes_id, nxt, y_val),
            blocks.coordinates(axes_id, cur, y_val),
        ])
        cur = nxt
        guard += 1


def _binding_riemann_rectangles(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    tracker_id = blocks.first_input(node_id, "tracker")
    if axes_id not in blocks.nodes or tracker_id not in blocks.trackers:
        raise ValueError("Reactive Riemann Rectangles requires connected axes and tracker.")
    tree = parse_expression(p["expression"], {"x"})
    low, high = float(p["x_min"]), float(p["x_max"])
    count = max(1, min(40, int(round(blocks.trackers[tracker_id]))))
    dx = (high - low) / count
    shape.fill = float(p["opacity"])
    shape.paths = []
    for idx in range(count):
        x0 = low + idx * dx
        x1 = low + (idx + 1) * dx
        y_val = bounded_value(tree, {"x": x0})
        shape.paths.append([
            blocks.coordinates(axes_id, x0, 0.0),
            blocks.coordinates(axes_id, x1, 0.0),
            blocks.coordinates(axes_id, x1, y_val),
            blocks.coordinates(axes_id, x0, y_val),
        ])


def _area_under_curve(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    tracker_id = blocks.first_input(node_id, "tracker")
    if axes_id not in blocks.nodes or tracker_id not in blocks.trackers:
        raise ValueError("Reactive Area Under Curve requires connected axes and tracker.")
    tree = parse_expression(p["expression"], {"x"})
    low, high = float(p["x_min"]), float(p["x_max"])
    min_bound = low + min(0.001, (high - low) / 2.0)
    until = max(min_bound, min(high, blocks.trackers[tracker_id]))
    curve_pts = [
        blocks.coordinates(axes_id, x_val, bounded_value(tree, {"x": x_val}))
        for x_val in (low + (until - low) * i / 64 for i in range(65))
    ]
    shape.fill = float(p["opacity"])
    shape.paths = [[blocks.coordinates(axes_id, low, 0.0), *curve_pts, blocks.coordinates(axes_id, until, 0.0)]]


def _brace(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    target_id = blocks.first_input(node_id, "object")
    if target_id not in blocks.geometry:
        raise ValueError("Brace requires a supported object.")
    shape.closed = False
    shape.color = "#ffffff"
    shape.paths = brace_paths(blocks.geometry[target_id].bounds(), str(p.get("direction", "down")))


def _surrounding_rectangle(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    target_id = blocks.first_input(node_id, "object")
    if target_id not in blocks.geometry:
        raise ValueError("Surrounding Rectangle requires a supported object.")
    b = float(p["buff"])
    left, bottom, right, top = blocks.geometry[target_id].bounds()
    shape.paths = [box_path(left - b, bottom - b, right + b, top + b)]


def _group(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    child_ids = [cid for cid in blocks.inputs.get((node_id, "objects"), ()) if cid in blocks.geometry]
    if not child_ids:
        raise ValueError("Group has no evaluable child objects.")
    children = [blocks.geometry[cid] for cid in child_ids]
    all_closed = all(child.closed for child in children)
    shape.closed = all_closed
    shape.paths = []
    for child in children:
        if child.closed and not all_closed:
            for path in child.paths:
                shape.paths.append([*path, path[0]] if path and path[0] != path[-1] else list(path))
        else:
            shape.paths.extend([list(path) for path in child.paths])
    shape.color = children[0].color
    shape.fill = children[0].fill if all_closed else 0.0
    if any(child.fidelity == "approximate" for child in children):
        shape.fidelity = "approximate"


def _basis_scene(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    shape.closed = False
    shape.stroke = 0.85
    shape.color = "#58a6ff"
    shape.paths = []
    for ix in range(-4, 5):
        shape.paths.append([(float(ix), -3.0), (float(ix), 3.0)])
    for iy in range(-3, 4):
        shape.paths.append([(-4.0, float(iy)), (4.0, float(iy))])
    shape.paths.extend(arrow_paths((0.0, 0.0), (1.0, 0.0)))
    shape.paths.extend(arrow_paths((0.0, 0.0), (0.0, 1.0)))


def _project_vector(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    vec_id = blocks.first_input(node_id, "vector")
    dir_id = blocks.first_input(node_id, "direction")
    if vec_id not in blocks.vectors or dir_id not in blocks.vectors:
        raise ValueError("Vector projection requires two vector values.")
    ux, uy = blocks.vectors[vec_id]
    dx, dy = blocks.vectors[dir_id]
    denom = dx * dx + dy * dy
    if denom < 1e-12:
        raise ValueError("Projection direction vector cannot be zero.")
    coeff = (ux * dx + uy * dy) / denom
    proj = (coeff * dx, coeff * dy)
    shape.closed = False
    shape.paths = [*arrow_paths((0.0, 0.0), (ux, uy)), *arrow_paths((0.0, 0.0), (dx, dy)), *arrow_paths((0.0, 0.0), proj)]
    if p.get("show_perpendicular", True) and math.hypot(ux - proj[0], uy - proj[1]) > 1e-6:
        shape.paths.extend(dashed_line_paths((ux, uy), proj, 0.12))


def _histogram(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    if axes_id not in blocks.nodes:
        raise ValueError("Histogram requires connected axes.")
    low, high, bins = float(p["minimum"]), float(p["maximum"]), int(p["bins"])
    edges = [low + (high - low) * index / bins for index in range(bins)] + [high]
    counts = [0] * bins
    for val in p["samples"]:
        idx = max(0, min(bins - 1, bisect_right(edges, float(val)) - 1))
        counts[idx] += 1
    shape.fill = 0.78
    shape.paths = [
        [
            blocks.coordinates(axes_id, edges[i], 0.0),
            blocks.coordinates(axes_id, edges[i + 1], 0.0),
            blocks.coordinates(axes_id, edges[i + 1], float(count)),
            blocks.coordinates(axes_id, edges[i], float(count)),
        ]
        for i, count in enumerate(counts)
        if count > 0
    ]
    if not shape.paths:
        shape.paths = [box_path(*blocks.coordinates(axes_id, low, 0.0), *blocks.coordinates(axes_id, high, 0.01))]


def _text(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    w, h = text_dimensions(kind, p)
    cx, cy = (0.0, 3.4) if kind == "text_title" else (float(p.get("x", 0.0)), float(p.get("y", 0.0)))
    shape.fill = 0.08
    shape.paths = [box_path(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)]


def _math_terms(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    w, h = text_dimensions(kind, p)
    cx, cy = float(p.get("x", 0.0)), float(p.get("y", 0.0))
    terms = [str(term) for term in p.get("terms", [])] or ["x"]
    weights = [max(len(term), 1) + 0.5 for term in terms]
    total_weight = sum(weights)
    left_edge = cx - w / 2.0
    shape.term_boxes = []
    shape.paths = []
    cursor_x = left_edge
    for weight in weights:
        tw = w * (weight / total_weight)
        pad = min(0.04, tw * 0.08)
        tb = (cursor_x + pad, cy - h / 2.0, cursor_x + tw - pad, cy + h / 2.0)
        shape.term_boxes.append(tb)
        shape.paths.append(box_path(*tb))
        cursor_x += tw
    shape.fill = 0.08


def _text_highlight_term(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    eq_id = blocks.first_input(node_id, "equation")
    if eq_id not in blocks.geometry:
        raise ValueError("Highlight Term requires a supported equation.")
    eq_geom = blocks.geometry[eq_id]
    idx = int(p["term_index"])
    if eq_geom.term_boxes and 0 <= idx < len(eq_geom.term_boxes):
        left, bottom, right, top = eq_geom.term_boxes[idx]
    else:
        left, bottom, right, top = eq_geom.bounds()
    buff = 0.08
    shape.fill = float(p["opacity"])
    shape.paths = [box_path(left - buff, bottom - buff, right + buff, top + buff)]


def _text_decimal_number(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    val = float(p["value"])
    dp = int(p["decimal_places"])
    formatted = f"{val:+.{dp}f}" if p.get("include_sign") else f"{val:.{dp}f}"
    w, h = 0.24 * max(len(formatted), 1), 0.52
    shape.fill = 0.08
    shape.paths = [box_path(-w / 2.0, -h / 2.0, w / 2.0, h / 2.0)]


def _decimal_readout(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    tracker_id = blocks.first_input(node_id, "tracker")
    if tracker_id not in blocks.trackers:
        raise ValueError("Decimal Readout requires a connected tracker.")
    val = blocks.trackers[tracker_id]
    dp = int(p["precision"])
    scale = float(p.get("font_size", 26)) / 48.0
    formatted = f"{val:.{dp}f}"
    w, h = 0.24 * scale * max(len(formatted), 1), 0.52 * scale
    cx, cy = float(p["position"][0]), float(p["position"][1])
    shape.fill = 0.08
    shape.paths = [box_path(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0)]


def _text_point_label(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    point_id = blocks.first_input(node_id, "point")
    if point_id not in blocks.geometry:
        raise ValueError("Point Label requires a supported target.")
    label = str(p.get("label", ""))
    w, h = 0.30 * max(len(label), 1), 0.60
    box = beside_bounds(blocks.geometry[point_id].bounds(), str(p.get("direction", "up")), float(p.get("buff", 0.15)), w, h)
    shape.fill = 0.08
    shape.paths = [box_path(*box)]


def _text_coordinate_label(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    axes_id = blocks.first_input(node_id, "axes")
    if axes_id not in blocks.nodes:
        raise ValueError("Coordinate Label requires connected axes.")
    px, py = blocks.coordinates(axes_id, float(p["x"]), float(p["y"]))
    label = str(p.get("label", ""))
    w, h = 0.30 * max(len(label), 1), 0.60
    box = beside_bounds((px - 0.08, py - 0.08, px + 0.08, py + 0.08), str(p.get("direction", "up")), 0.12, w, h)
    shape.closed = False
    dot_loop = circle_points(px, py, 0.08, 0.08, 16)
    rect = box_path(*box)
    shape.paths = [[*dot_loop, dot_loop[0]], [*rect, rect[0]]]


def _matrix(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    entries = p["entries"]
    rows, cols = len(entries), len(entries[0]) if entries else 0
    shape.closed = False
    shape.paths = matrix_paths(rows, cols)


def _matrix_inverse(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    mat_id = blocks.first_input(node_id, "matrix")
    if mat_id not in blocks.matrices:
        raise ValueError("Matrix Inverse requires a connected matrix value.")
    inv = invert_matrix(blocks.matrices[mat_id])
    shape.closed = False
    shape.paths = matrix_paths(len(inv), len(inv[0]), prefix_width=1.1)


def _force_diagram(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    force_ids = [fid for fid in blocks.inputs.get((node_id, "forces"), ()) if fid in blocks.vectors]
    ox, oy = float(p["origin"][0]), float(p["origin"][1])
    scale = float(p["scale"])
    shape.closed = False
    shape.color = "#58a6ff"
    body = box_path(ox - 0.4, oy - 0.31, ox + 0.4, oy + 0.31)
    shape.paths = [[*body, body[0]]]
    for fid in force_ids:
        fx, fy = blocks.vectors[fid]
        shape.paths.extend(arrow_paths((ox, oy), (ox + scale * fx, oy + scale * fy)))


def _quantity_arrow(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    ox, oy = float(p["origin"][0]), float(p["origin"][1])
    scale = float(p["scale"])
    vec: Point | None = None
    for handle in ("force", "velocity", "acceleration", "momentum", "impulse"):
        src = blocks.first_input(node_id, handle)
        if src and src in blocks.vectors:
            vec = blocks.vectors[src]
            break
    if vec is None:
        raise ValueError("Quantity Arrow requires a connected vector quantity.")
    shape.closed = False
    shape.paths = arrow_paths((ox, oy), (ox + scale * vec[0], oy + scale * vec[1]))


def _graph(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    n_vertices = int(p["vertex_count"])
    size = float(p["size"])
    positions: dict[int, Point] = {}
    for idx in range(n_vertices):
        angle = 2.0 * math.pi * idx / max(1, n_vertices)
        positions[idx + 1] = (size * math.cos(angle), size * math.sin(angle))
    shape.closed = False
    shape.color = str(p.get("vertex_color", "#e1e8f1"))
    shape.paths = []
    for u, v in p.get("edges", []):
        if int(u) in positions and int(v) in positions:
            shape.paths.append([positions[int(u)], positions[int(v)]])
    for vx, vy in positions.values():
        ring = circle_points(vx, vy, 0.22, 0.22, 20)
        shape.paths.append([*ring, ring[0]])
    shape.metadata["vertices"] = positions
    shape.metadata["edges"] = [(int(u), int(v)) for u, v in p.get("edges", [])]


def _breadth_first(blocks: Blocks, node_id: str, kind: str, p: dict[str, Any], shape: Geometry) -> None:
    graph_id = blocks.first_input(node_id, "graph")
    if graph_id not in blocks.geometry or "vertices" not in blocks.geometry[graph_id].metadata:
        raise ValueError("Breadth-first traversal requires a connected network graph.")
    positions = blocks.geometry[graph_id].metadata["vertices"]
    adj: dict[int, list[int]] = {v: [] for v in positions}
    for u, v in blocks.geometry[graph_id].metadata.get("edges", []):
        if u in adj and v in adj:
            adj[u].append(v)
            adj[v].append(u)
    for neighbors in adj.values():
        neighbors.sort()
    start_v = int(p["start_vertex"])
    visited: list[int] = []
    seen_v: set[int] = set()
    if start_v in adj:
        queue = deque([start_v])
        seen_v.add(start_v)
        while queue:
            cur_v = queue.popleft()
            visited.append(cur_v)
            for nxt_v in adj[cur_v]:
                if nxt_v not in seen_v:
                    seen_v.add(nxt_v)
                    queue.append(nxt_v)
    shape.closed = False
    shape.paths = []
    for v in visited:
        vx, vy = positions[v]
        box = box_path(vx - 0.16, vy + 0.26, vx + 0.16, vy + 0.56)
        shape.paths.append([*box, box[0]])
    if not shape.paths:
        raise ValueError("Breadth-first traversal visited no vertices.")


_DRAW: dict[str, Callable[[Blocks, str, str, dict[str, Any], Geometry], None]] = {
    "circle": _round,
    "dot": _round,
    "ellipse": _round,
    "point_on_graph": _round,
    "binding_parametric_point": _parametric_point,
    "square": _box,
    "rectangle": _box,
    "triangle": _triangle,
    "regular_polygon": _regular_polygon,
    "star": _star,
    "polygon": _polygon,
    "line": _line,
    "dashed_line": _dashed_line,
    "arrow": _arrow,
    "double_arrow": _arrow,
    "vector": _vector,
    "arc": _arc,
    "sector": _sector,
    "annulus": _annulus,
    "annular_sector": _annular_sector,
    "axes": _axes,
    "number_plane": _number_plane,
    "function_graph": _function_graph,
    "tangent_line": _tangent_line,
    "plot_tangent_at_x": _tangent_at_x,
    "reactive_secant": _reactive_secant,
    "plot_riemann_rectangles": _riemann_rectangles,
    "binding_riemann_rectangles": _binding_riemann_rectangles,
    "binding_area_under_curve": _area_under_curve,
    "brace": _brace,
    "surrounding_rectangle": _surrounding_rectangle,
    "group": _group,
    "basis_scene": _basis_scene,
    "algebra_project_vector": _project_vector,
    "statistics_histogram": _histogram,
    "text": _text,
    "formula": _text,
    "text_title": _text,
    "math_terms": _math_terms,
    "text_highlight_term": _text_highlight_term,
    "text_decimal_number": _text_decimal_number,
    "binding_decimal_readout": _decimal_readout,
    "text_point_label": _text_point_label,
    "text_coordinate_label": _text_coordinate_label,
    "matrix": _matrix,
    "algebra_matrix_inverse": _matrix_inverse,
    "mechanics_force_diagram": _force_diagram,
    "mechanics_quantity_arrow": _quantity_arrow,
    "network_graph": _graph,
    "network_breadth_first": _breadth_first,
}
SHAPES = _DRAW.keys() | {"binding_trace_path"} | DERIVED_SHAPES | SPATIAL_SHAPES
