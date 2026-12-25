from __future__ import annotations

from math import dist
from typing import Any

from .builders import COLOR, _node, _p, _port

AXES_3D_INPUT = [_port("axes", "3D Axes", "mobject", required=True, requires_capabilities=["three_dimensional_axes"])]
_POSITION = _p("vector3", [1, 1, 1], min_value=-10, max_value=10)
_ORIGIN = {**_POSITION, "default": [0, 0, 0]}
_ENDPOINTS = {"start": _ORIGIN, "end": {**_POSITION, "default": [2, 1, 1]}, "color": COLOR}
_RADIUS = _p("number", 1, min=0.15, max=3)
_HEIGHT = _p("number", 2.5, min=0.25, max=6)
_SOLID = {"center": _ORIGIN, "color": COLOR, "opacity": _p("number", 0.72, min=0.1, max=1)}
_PLANE = _p("enum", "xy", options=["xy", "xz", "yz"])
_SURFACE_STYLE = {"color": COLOR, "opacity": _p("number", 0.65, min=0.1, max=1),
                  "resolution": _p("integer", 12, min=6, max=24)}
_XY_DOMAIN = {f"{axis}_{end}": _p("number", value, min=-8, max=8)
              for axis in "xy" for end, value in (("min", -2), ("max", 2))}
_UV_DOMAIN = {f"{axis}_{end}": _p("number", value, min=-8, max=8)
              for axis in "uv" for end, value in (("min", -2), ("max", 2))}
_CAMERA_VIEW = {"phi_degrees": _p("number", 65, min=0, max=180),
                "theta_degrees": _p("number", -45, min=-360, max=360),
                "roll_degrees": _p("number", 0, min=-180, max=180),
                "zoom": _p("number", 1, min=0.35, max=2.5)}


def _capability_input(handle: str, label: str, capability: str) -> dict[str, Any]:
    return _port(handle, label, "mobject", required=True, requires_capabilities=[capability])


def _object(name: str, title: str, description: str, parameters: dict[str, Any], tags: list[str],
            subcategory: str, *, inputs: list[dict[str, Any]] | None = None,
            capability: str | None = None) -> dict[str, Any]:
    return _node(f"three_d.{name}", title, "3D & Camera", description, f"three_d_{name}", parameters,
                 inputs=inputs, outputs=[_port("object", title, "mobject", capabilities=[capability])] if capability else None,
                 tags=tags, subcategory=subcategory)


def _camera(name: str, title: str, description: str, parameters: dict[str, Any], tags: list[str],
            *, takes_object: bool = False) -> dict[str, Any]:
    return _node(f"camera.{name}", title, "3D & Camera", description, f"camera_{name}", parameters,
                 inputs=[_port("object", "Object", "mobject", required=True)] if takes_object else [],
                 outputs=[_port("animation", "Timeline Action", "animation")], tags=tags,
                 subcategory="Camera", execution_behavior="animation")


THREE_D_COMPONENTS = [
    _object("axes", "3D Axes", "Build an x, y, z coordinate system with independent data ranges and lengths.",
            {**{f"{axis}_{bound}": _p("number", limit, min=-12 if bound == "min" else 0,
                                       max=0 if bound == "min" else 12)
                for axis in "xyz" for bound, limit in (("min", -3), ("max", 3))},
             **{f"{axis}_length": _p("number", 4.5, min=1, max=10) for axis in "xyz"}, "color": COLOR},
            ["three dimensional axes", "3D coordinates", "x y z axes"], "3D Coordinates", capability="three_dimensional_axes"),
    _object("point", "3D Point", "Place a sphere marker at x, y, z on connected 3D Axes.",
            {"point": _POSITION, "radius": _p("number", 0.11, min=0.04, max=0.4), "color": COLOR},
            ["3D point", "point in space", "coordinates"], "3D Coordinates", inputs=AXES_3D_INPUT, capability="three_dimensional_point"),
    _object("line", "3D Line Segment", "Connect two 3D coordinates with a solid line on the connected axes.",
            {**_ENDPOINTS, "thickness": _p("number", 0.03, min=0.01, max=0.15)}, ["3D line", "segment", "space geometry"],
            "3D Coordinates", inputs=AXES_3D_INPUT),
    _object("vector", "3D Vector", "Draw a directed arrow from one coordinate to another on connected 3D Axes.",
            _ENDPOINTS, ["3D vector", "direction", "arrow", "displacement"], "3D Coordinates",
            inputs=AXES_3D_INPUT, capability="three_dimensional_vector"),
    _object("vector_components", "3D Vector Components", "Draw three steps along x, y, and z whose sum is the connected vector.",
            {"x_color": _p("color", "#e88691"), "y_color": _p("color", "#91d4bd"), "z_color": COLOR},
            ["vector decomposition", "components", "spatial vector"], "3D Coordinates",
            inputs=[_capability_input("vector", "3D Vector", "three_dimensional_vector")]),
    _object("coordinate_grid", "3D Grid Slice", "Draw an XY, XZ, or YZ grid at a selected coordinate on the remaining axis.",
            {"plane": _PLANE, "level": _p("number", 0, min=-10, max=10), "extent": _p("integer", 2, min=1, max=5), "color": COLOR},
            ["coordinate plane", "3D grid", "cross section"], "3D Coordinates", inputs=AXES_3D_INPUT),
    _object("project_point", "Project a 3D Point", "Mark the orthogonal projection onto a coordinate plane and draw the drop segment.",
            {"plane": _PLANE, "color": COLOR}, ["orthogonal projection", "drop perpendicular", "coordinate plane"], "3D Coordinates",
            inputs=[*AXES_3D_INPUT, _capability_input("point", "3D Point", "three_dimensional_point")]),
    _object("polygon_face", "3D Polygon Face", "Fill a planar face defined by ordered 3D coordinates on connected axes.",
            {"vertices": _p("matrix", [[0, 0, 0], [2, 0, 0], [2, 1, 1], [0, 1, 1]],
                            min_rows=3, max_rows=12, min_cols=3, max_cols=3, min_value=-10, max_value=10),
             "opacity": _SOLID["opacity"], "color": COLOR}, ["3D face", "polygon", "planar", "geometry"],
            "3D Coordinates", inputs=AXES_3D_INPUT),
    _object("rectangular_prism", "Rectangular Prism", "Build a rectangular solid with independent width, height, and depth.",
            {**_SOLID, "dimensions": _p("vector3", [3, 2, 1.5], min_value=0.2, max_value=5)},
            ["cube", "cuboid", "rectangular box", "prism"], "Solids"),
    _object("sphere", "Sphere or Ellipsoid", "Build a sphere with independent radii and an optional polar cutoff for a partial shell.",
            {**_SOLID, "radii": _p("vector3", [1.5, 1.5, 1.5], min_value=0.15, max_value=4),
             "polar_degrees": _p("number", 180, min=15, max=180)},
            ["sphere", "hemisphere", "ellipsoid", "shell"], "Solids"),
    _object("cone", "Cone", "Build a cone with a chosen base radius and height. Close its base with the optional cap.",
            {**_SOLID, "base_radius": _RADIUS, "height": _HEIGHT, "cap": _p("boolean", True)},
            ["cone", "conical surface", "solid"], "Solids"),
    _object("cylinder", "Cylinder", "Build a cylinder with a chosen radius and height. Toggle its end caps to show the open surface.",
            {**_SOLID, "radius": _RADIUS, "height": _HEIGHT, "cap": _p("boolean", True)},
            ["cylinder", "cylindrical surface", "solid"], "Solids"),
    _object("torus", "Torus", "Build a torus with independent ring and tube radii.",
            {**_SOLID, "ring_radius": {**_RADIUS, "default": 1.6}, "tube_radius": {**_RADIUS, "default": 0.5}},
            ["torus", "ring", "donut", "surface"], "Solids"),
    _object("parametric_curve", "3D Parametric Curve", "Trace x(t), y(t), and z(t) on connected 3D Axes over a bounded interval.",
            {**{f"{axis}_expression": _p("expression_t", expression, max_length=120)
                for axis, expression in zip("xyz", ("cos(t)", "sin(t)", "0.35*t"), strict=True)},
             "t_min": _p("number", 0, min=-12, max=12), "t_max": _p("number", 6.28, min=-12, max=12), "color": COLOR},
            ["3D curve", "helix", "space curve", "parametric"], "Curves & Surfaces",
            inputs=AXES_3D_INPUT, capability="three_dimensional_curve"),
    _object("curve_label", "Label a 3D Curve", "Place a text label near a fractional position along the connected curve.",
            {"label": _p("text", "Curve", max_length=28), "fraction": _p("number", 0.65, min=0, max=1), "color": COLOR},
            ["curve label", "annotation", "3D text"], "Curves & Surfaces",
            inputs=[_capability_input("curve", "3D Parametric Curve", "three_dimensional_curve")]),
    _object("parametric_surface", "3D Parametric Surface", "Map u and v to three coordinate expressions on connected 3D Axes.",
            {**{f"{axis}_expression": _p("expression_uv", expression, max_length=120)
                for axis, expression in zip("xyz", ("cos(u)*(1 + 0.2*v)", "sin(u)*(1 + 0.2*v)", "v"), strict=True)},
             **_UV_DOMAIN, **_SURFACE_STYLE, "u_min": {**_UV_DOMAIN["u_min"], "default": -3.14},
             "u_max": {**_UV_DOMAIN["u_max"], "default": 3.14}},
            ["parametric surface", "uv surface", "3D plot"], "Curves & Surfaces", inputs=AXES_3D_INPUT),
    _object("height_surface", "Height Surface", "Plot the graph of z = f(x,y) over a rectangular domain on connected 3D Axes.",
            {"expression": _p("expression2d", "0.35*(x**2 - y**2)", max_length=120), **_XY_DOMAIN, **_SURFACE_STYLE},
            ["height field", "function of two variables", "saddle", "surface graph"], "Curves & Surfaces",
            inputs=AXES_3D_INPUT, capability="height_surface"),
    _object("tangent_plane", "Tangent Plane", "Approximate the local tangent plane to a connected height surface at an interior point.",
            {"point": _p("vector", [0.6, 0.4]), "extent": _p("number", 0.8, min=0.15, max=2), "color": _p("color", "#f1c27d")},
            ["tangent plane", "partial derivatives", "linear approximation"], "Curves & Surfaces",
            inputs=[_capability_input("surface", "Height Surface", "height_surface")]),
    _object("surface_mesh", "Height Surface Mesh", "Trace constant x and constant y curves along the connected height surface.",
            {"lines": _p("integer", 6, min=2, max=12), "color": _p("color", "#b3d6fc")},
            ["wireframe", "surface mesh", "isocurves"], "Curves & Surfaces",
            inputs=[_capability_input("surface", "Height Surface", "height_surface")]),
    _camera("set_orientation", "Set Camera Orientation", "Set the pitch, orbit angle, roll, and zoom at the start of this event.",
            _CAMERA_VIEW, ["camera setup", "set camera", "orientation", "view angle"]),
    _camera("move", "Move 3D Camera", "Animate the camera to a new orientation and zoom over the timeline event.",
            {**_CAMERA_VIEW, "theta_degrees": {**_CAMERA_VIEW["theta_degrees"], "default": 35}},
            ["camera move", "camera orbit", "rotate view", "zoom camera"]),
    _camera("ambient_rotation", "Ambient Camera Rotation", "Rotate the camera at a constant rate for the event duration, then stop.",
            {"degrees_per_second": _p("number", 25, min=-120, max=120),
             "axis": _p("enum", "theta", options=["theta", "phi", "gamma"])},
            ["ambient rotation", "orbit continuously", "camera motion"]),
    _camera("fixed_in_frame", "Pin to Camera Frame", "Show an object in screen coordinates so it stays in place as the camera moves.",
            {}, ["fixed in frame", "HUD", "overlay", "screen title"], takes_object=True),
    _camera("fixed_orientation", "Face the Camera", "Show an object at its position in space and keep it facing the camera as the view changes.",
            {}, ["billboard", "3D label", "fixed orientation", "face camera"], takes_object=True),
]

THREE_D_MANIM_SYMBOLS = {
    "three_d.axes": ("ThreeDAxes",), "three_d.point": ("Dot3D", "ThreeDAxes"),
    "three_d.line": ("Line3D", "ThreeDAxes"), "three_d.vector": ("Arrow3D", "ThreeDAxes"),
    "three_d.vector_components": ("Arrow3D", "Line", "VGroup"), "three_d.coordinate_grid": ("ThreeDAxes", "Line", "VGroup"),
    "three_d.project_point": ("ThreeDAxes", "Dot3D", "DashedLine"), "three_d.polygon_face": ("ThreeDAxes", "Polygon"),
    "three_d.rectangular_prism": ("Prism",), "three_d.sphere": ("Sphere",), "three_d.cone": ("Cone",),
    "three_d.cylinder": ("Cylinder",), "three_d.torus": ("Torus",),
    "three_d.parametric_curve": ("ParametricFunction", "ThreeDAxes"), "three_d.curve_label": ("ParametricFunction", "Text"),
    "three_d.parametric_surface": ("Surface", "ThreeDAxes"), "three_d.height_surface": ("Surface", "ThreeDAxes"),
    "three_d.tangent_plane": ("Polygon", "ThreeDAxes"), "three_d.surface_mesh": ("ParametricFunction", "ThreeDAxes"),
    "camera.set_orientation": ("ThreeDScene.set_camera_orientation",),
    "camera.move": ("ThreeDScene.move_camera",),
    "camera.ambient_rotation": ("ThreeDScene.begin_ambient_camera_rotation", "ThreeDScene.stop_ambient_camera_rotation"),
    "camera.fixed_in_frame": ("ThreeDScene.add_fixed_in_frame_mobjects",),
    "camera.fixed_orientation": ("ThreeDScene.add_fixed_orientation_mobjects",),
}


def three_d_parameter_error(kind: str, p: dict[str, Any]) -> str | None:
    if kind in {"three_d_line", "three_d_vector"} and dist(p["start"], p["end"]) < 0.001:
        return "Start and end coordinates must be different."
    if kind == "three_d_torus" and p["tube_radius"] >= p["ring_radius"]:
        return "Tube radius must be smaller than ring radius."
    if kind == "three_d_polygon_face":
        base, *points = p["vertices"]
        vectors = [tuple(x - y for x, y in zip(point, base, strict=True)) for point in points]
        if len(set(map(tuple, p["vertices"]))) != len(p["vertices"]):
            return "Use a different position for each face vertex."
        normal = None
        a, b, c = vectors[0]
        for x, y, z in vectors[1:]:
            candidate = (b*z - c*y, c*x - a*z, a*y - b*x)
            magnitude = sum(value * value for value in candidate) ** 0.5
            if magnitude > 1e-6:
                normal = tuple(value / magnitude for value in candidate)
                break
        if normal is None or any(abs(sum(n * v for n, v in zip(normal, vec, strict=True))) > 1e-5 for vec in vectors):
            return "Face vertices must be coplanar and must not all lie on one line."
    return None

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
THREE_D_PRESENTATION: dict[str, dict] = {
    "camera.ambient_rotation": {"parameters": {"axis": {
        "label": "Rotation", "group": "Camera",
        "help": "Which camera angle keeps changing: Orbit circles the vertical axis, Tilt raises or lowers the view, Roll spins it.",
        "optionLabels": {"theta": "Orbit (theta)", "phi": "Tilt (phi)", "gamma": "Roll (gamma)"}}}},
    "three_d.point": {"parameters": {"radius": {"label": "Dot size", "help": "Radius of the marker."}}},
    "three_d.coordinate_grid": {"parameters": {"extent": {"help": "How many units the grid reaches each side of the origin."}}},
    "three_d.cone": {"parameters": {"height": {"help": "Height of the cone from base to tip."}, "cap": {"label": "Closed base", "help": "Close the base with a flat disc."}}},
    "three_d.cylinder": {"parameters": {"height": {"help": "Height of the cylinder."}}},
    "three_d.height_surface": {"parameters": {"expression": {"label": "Height z", "help": "Height as a function of x and y. You can use + - * / ^, pi, e, sin, cos, tan, exp, ln, sqrt and abs."}}},
    "three_d.tangent_plane": {"parameters": {
        "point": {"label": "Point", "help": "(x, y) on the surface where the plane touches, in the axes' units.", "unit": "axis units"},
        "extent": {"label": "Half size", "help": "Half the side length of the plane patch, along x and y.", "unit": "axis units"}}},
}
