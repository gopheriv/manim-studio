from __future__ import annotations

from typing import Any

from .catalog.builders import (  # noqa: F401  (re-exported registry vocabulary)
    ANALYTIC_PATH_KINDS,
    ANIMATION_KINDS,
    COLOR,
    CONTROL_KINDS,
    COORDINATE_SYSTEM_INPUT,
    MOBJECT_INPUT,
    OBJECT,
    SCENE_INPUT,
    SCENE_KINDS,
    SCENE_OUTPUT,
    TRACKER_INPUT,
    _node,
    _p,
    _port,
)

COMPONENTS: list[dict[str, Any]] = [
    _node("scene.create", "Create Scene", "Scene", "Start a scene configuration chain. Connect scene settings blocks in order before rendering.", "scene_create", {}, inputs=[], outputs=SCENE_OUTPUT, tags=["scene", "root", "configuration"]),
    _node("scene.configure_camera", "Configure Camera Frame", "Scene", "Set the width and height of the visible scene frame in Manim scene units.", "scene_configure_camera", {"frame_width": _p("number", 14.222, min=2, max=30), "frame_height": _p("number", 8, min=2, max=20)}, inputs=SCENE_INPUT, outputs=SCENE_OUTPUT, tags=["camera", "frame", "viewport"]),
    _node("scene.set_background", "Set Background", "Scene", "Set the Manim scene background color.", "scene_set_background", {"background": _p("color", "#101722")}, inputs=SCENE_INPUT, outputs=SCENE_OUTPUT, tags=["background", "color", "scene"]),
    _node("scene.configure_resolution", "Configure Resolution", "Scene", "Set the output video pixel width and height.", "scene_configure_resolution", {"pixel_width": _p("integer", 854, min=256, max=3840), "pixel_height": _p("integer", 480, min=144, max=2160)}, inputs=SCENE_INPUT, outputs=SCENE_OUTPUT, tags=["resolution", "pixels", "video"]),
    _node("scene.set_frame_rate", "Set Frame Rate", "Scene", "Set the output frames per second.", "scene_set_frame_rate", {"frame_rate": _p("integer", 30, min=1, max=60)}, inputs=SCENE_INPUT, outputs=SCENE_OUTPUT, tags=["fps", "frame rate", "timing"]),
    _node("geometry.circle", "Circle", "Geometry", "Draw a circle with a configurable radius.", "circle", {"radius": _p("number", 1, min=0.05, max=8), "color": COLOR}, tags=["circle", "shape", "geometry"]),
    _node("geometry.square", "Square", "Geometry", "Draw a square with a configurable side length.", "square", {"side": _p("number", 2, min=0.05, max=12), "color": COLOR}, tags=["square", "rectangle", "shape"]),
    _node("geometry.rectangle", "Rectangle", "Geometry", "Draw a rectangle with independent width and height.", "rectangle", {"width": _p("number", 3, min=0.05, max=14), "height": _p("number", 2, min=0.05, max=10), "color": COLOR}, tags=["rectangle", "shape"]),
    _node("geometry.triangle", "Triangle", "Geometry", "Draw an equilateral triangle.", "triangle", {"size": _p("number", 2, min=0.05, max=10), "color": COLOR}, tags=["triangle", "polygon"]),
    _node("geometry.polygon", "Polygon", "Geometry", "Draw a polygon from a list of two-dimensional vertices.", "polygon", {"vertices": _p("vector_list", [[-1, -1], [1, -1], [0, 1]], min_items=3, max_items=20), "color": COLOR}, tags=["polygon", "vertices"]),
    _node("geometry.line", "Line", "Geometry", "Draw a line segment between two points.", "line", {"start": _p("vector", [-2, 0]), "end": _p("vector", [2, 0]), "color": COLOR}, tags=["line", "segment"]),
    _node("geometry.arrow", "Arrow", "Geometry", "Draw a directional arrow between two points.", "arrow", {"start": _p("vector", [-2, 0]), "end": _p("vector", [2, 0]), "color": COLOR}, tags=["arrow", "direction"]),
    _node("geometry.vector", "Vector", "Geometry", "Draw a vector from the origin to (x, y).", "vector", {"x": _p("number", 2, min=-10, max=10), "y": _p("number", 1, min=-10, max=10), "color": COLOR}, tags=["vector", "linear algebra"]),
    _node("geometry.dot", "Dot", "Geometry", "Place a dot at a coordinate.", "dot", {"x": _p("number", 0, min=-12, max=12), "y": _p("number", 0, min=-8, max=8), "radius": _p("number", 0.08, min=0.02, max=0.5), "color": COLOR}, tags=["point", "marker"]),
    _node("geometry.axes", "Axes", "Geometry", "Create a coordinate system with configurable data ranges and scene lengths.", "axes", {"x_min": _p("number", -5, min=-20, max=0), "x_max": _p("number", 5, min=0, max=20), "y_min": _p("number", -3, min=-20, max=0), "y_max": _p("number", 3, min=0, max=20), "x_length": _p("number", 12.8, min=2, max=20), "y_length": _p("number", 7.2, min=2, max=12), "color": COLOR}, outputs=[_port("object", "Coordinate System", "mobject", capabilities=["coordinate_system", "two_dimensional_axes"])], tags=["axes", "coordinates", "graph"]),
    _node("geometry.number_plane", "Number Plane", "Geometry", "Create a two-dimensional number plane with configurable data ranges and scene lengths.", "number_plane", {"x_min": _p("number", -5, min=-20, max=0), "x_max": _p("number", 5, min=0, max=20), "y_min": _p("number", -3, min=-20, max=0), "y_max": _p("number", 3, min=0, max=20), "x_length": _p("number", 12.8, min=2, max=20), "y_length": _p("number", 7.2, min=2, max=12), "color": COLOR}, outputs=[_port("object", "Coordinate System", "mobject", capabilities=["coordinate_system", "two_dimensional_axes"])], tags=["plane", "coordinates", "grid"]),
    _node("geometry.function_graph", "Function Graph", "Plotting & Calculus", "Draw the graph of a formula in x, such as x^2 or sin(2x), on coordinate axes if connected.", "function_graph", {
        "expression": _p("expression", "x**2", max_length=120), "x_min": _p("number", -3, min=-10, max=0),
        "x_max": _p("number", 3, min=0, max=10), "color": COLOR,
        "discontinuities": _p("number_list", [], min_items=0, max_items=8, min_value=-10, max_value=10),
    }, inputs=[_port("axes", "Axes", "mobject", requires_capabilities=["coordinate_system"])], tags=["function", "plot", "parabola", "graph"], subcategory="Calculus"),
    _node("typography.text", "Text", "Text", "Display plain text using Manim's Text object at a configurable scene position.", "text", {"text": _p("text", "Hello, math!", max_length=160), "font_size": _p("integer", 36, min=12, max=96), "color": COLOR, "x": _p("number", 0, min=-12, max=12), "y": _p("number", 0, min=-8, max=8)}, tags=["label", "title", "text"]),
    _node("typography.formula", "Math Formula", "Text", "Render a restricted LaTeX math expression at a configurable scene position.", "formula", {"tex": _p("formula", r"y=x^2", max_length=120), "font_size": _p("integer", 48, min=12, max=96), "color": COLOR, "x": _p("number", 0, min=-12, max=12), "y": _p("number", 0, min=-8, max=8)}, tags=["equation", "latex", "math"]),
    _node("typography.math_terms", "Matchable Math Terms", "Text", "Render a bounded list of separate LaTeX parts so matching transforms can move identical terms independently.", "math_terms", {"terms": _p("text_list", ["x^2", "+", "y^2", "=", "1"], min_items=1, max_items=20, max_length=120, tex=True), "font_size": _p("integer", 48, min=12, max=96), "color": COLOR, "x": _p("number", 0, min=-12, max=12), "y": _p("number", 0, min=-8, max=8)}, outputs=[_port("object", "Matchable Equation", "mobject", capabilities=["matchable_equation"])], tags=["equation", "terms", "matching", "latex", "algebra"], subcategory="Equation Terms"),
    _node("algebra.matrix", "Matrix", "Algebra", "Display a numeric matrix.", "matrix", {"entries": _p("matrix", [[1, 2], [3, 4]], min_rows=1, max_rows=8, min_cols=1, max_cols=8), "color": COLOR}, tags=["matrix", "linear algebra"]),
    _node("algebra.basis_scene", "Grid and Basis Vectors", "Algebra", "Show a number plane and its two basis vectors as one transformable object.", "basis_scene", {}, tags=["grid", "basis", "linear transformation", "matrix"], subcategory="Basis and Transformations"),
    _node("reactive.scalar_tracker", "Number Tracker", "Trackers", "A number that can change while the video plays. Other blocks can follow it, and Animate Number Tracker changes it.", "scalar_tracker", {"value": _p("number", -2, min=-10, max=10)}, outputs=[_port("tracker", "Number Tracker", "tracker")], tags=["tracker", "scalar", "reactive", "calculus"], subcategory="Reactive Calculus"),
    _node("reactive.point_on_graph", "Point on Function Graph", "Trackers", "Keep a dot on a validated function of the connected coordinate system and scalar tracker.", "point_on_graph", {"expression": _p("expression", "x**2", max_length=120), "radius": _p("number", 0.09, min=0.03, max=0.3), "color": COLOR}, inputs=[*COORDINATE_SYSTEM_INPUT, *TRACKER_INPUT], tags=["point", "tracker", "function", "reactive"], subcategory="Reactive Calculus"),
    _node("reactive.secant_line", "Reactive Secant", "Trackers", "Keep a secant chord attached to a graph as a scalar tracker changes; choose a small delta to approach the tangent.", "reactive_secant", {"expression": _p("expression", "x**2", max_length=120), "delta": _p("number", 0.75, min=0.01, max=5), "color": _p("color", "#ffb454")}, inputs=[*COORDINATE_SYSTEM_INPUT, *TRACKER_INPUT], tags=["secant", "slope", "tangent", "tracker", "reactive", "calculus"], subcategory="Reactive Calculus"),
    _node("geometry.ellipse", "Ellipse", "Geometry", "Draw an ellipse with configurable dimensions.", "ellipse", {"width": _p("number", 3, min=0.05, max=14), "height": _p("number", 2, min=0.05, max=10), "color": COLOR}, tags=["oval", "ellipse"]),
    _node("geometry.arc", "Arc", "Geometry", "Draw a circular arc using angles in radians.", "arc", {"radius": _p("number", 1.5, min=0.05, max=8), "start_angle": _p("number", 0, min=-6.3, max=6.3), "angle": _p("number", 1.57, min=0.01, max=6.3), "color": COLOR}, tags=["arc", "angle", "circle"]),
    _node("geometry.regular_polygon", "Regular Polygon", "Geometry", "Draw a regular polygon with a selected number of sides.", "regular_polygon", {"sides": _p("integer", 6, min=3, max=16), "radius": _p("number", 1.5, min=0.05, max=8), "color": COLOR}, tags=["polygon", "regular"]),
    _node("geometry.star", "Star", "Geometry", "Draw a star polygon with adjustable points.", "star", {"points": _p("integer", 5, min=3, max=12), "outer_radius": _p("number", 1.5, min=0.1, max=8), "inner_radius": _p("number", 0.65, min=0.05, max=7), "color": COLOR}, tags=["star", "polygon"]),
    _node("geometry.brace", "Brace", "Geometry", "Place a brace next to another object.", "brace", {"direction": _p("enum", "down", options=["up", "down", "left", "right"])}, inputs=MOBJECT_INPUT, tags=["brace", "annotation"]),
    _node("geometry.surrounding_rectangle", "Surrounding Rectangle", "Geometry", "Draw a rectangle around another object.", "surrounding_rectangle", {"buff": _p("number", 0.15, min=0, max=1), "color": COLOR}, inputs=MOBJECT_INPUT, tags=["box", "highlight", "annotation"]),
    _node("geometry.group", "Group", "Geometry", "Group connected objects into one reusable Manim group.", "group", {}, inputs=[_port("objects", "Objects", "mobject", required=True, multiple=True)], tags=["group", "collection"]),
    _node("physics.projectile_path", "Projectile Path", "Physics", "Plot an ideal projectile trajectory from x(t), y(t) under constant gravity, with no air resistance.", "projectile_path", {"speed": _p("number", 5, min=0.1, max=30), "angle_degrees": _p("number", 55, min=1, max=89), "gravity": _p("number", 9.81, min=0.01, max=30), "initial_height": _p("number", 0, min=0, max=20), "color": COLOR}, tags=["projectile", "trajectory", "gravity", "kinematics", "physics"]),
    _node("physics.position", "Position (m)", "Physics", "Provide an initial two-dimensional position in meters. The typed kinematics path maps one meter to one Manim scene unit.", "position_value", {"x": _p("number", 0, min=-20, max=20), "y": _p("number", 0, min=-12, max=12)}, outputs=[_port("position", "Position · m", "position")], tags=["position", "initial position", "coordinates", "meters", "kinematics", "physics"]),
    _node("physics.velocity", "Velocity (m/s)", "Physics", "Provide an initial two-dimensional velocity in meters per second.", "velocity_value", {"x": _p("number", 2, min=-30, max=30), "y": _p("number", 0, min=-30, max=30)}, outputs=[_port("velocity", "Velocity · m/s", "velocity")], tags=["velocity", "initial velocity", "meters per second", "kinematics", "physics"]),
    _node("physics.acceleration", "Acceleration (m/s²)", "Physics", "Provide a constant two-dimensional acceleration in meters per second squared.", "acceleration_value", {"x": _p("number", 0, min=-30, max=30), "y": _p("number", -9.81, min=-30, max=30)}, outputs=[_port("acceleration", "Acceleration · m/s²", "acceleration")], tags=["acceleration", "meters per second squared", "kinematics", "physics"]),
    _node("physics.gravity", "Gravity (m/s²)", "Physics", "Provide the ideal downward gravitational acceleration vector (0, -g) in meters per second squared, with no air resistance.", "gravity_vector", {"g": _p("number", 9.81, min=0.01, max=30)}, outputs=[_port("acceleration", "Acceleration · m/s²", "acceleration")], tags=["gravity", "downward acceleration", "kinematics", "physics"]),
    _node("physics.force", "Force Vector (N)", "Physics", "Provide a constant two-dimensional force vector in newtons. Connect it with a mass to compute acceleration using Newton's second law.", "force_vector", {"x": _p("number", 0, min=-1000, max=1000), "y": _p("number", -9.81, min=-1000, max=1000)}, outputs=[_port("force", "Force · N", "force")], tags=["force", "newton", "vector", "physics"]),
    _node("physics.mass", "Mass", "Physics", "Provide a positive inertial mass in kilograms for Newton's second law.", "mass_value", {"mass": _p("number", 1, min=0.01, max=10000)}, outputs=[_port("mass", "Mass", "mass")], tags=["mass", "kilograms", "inertia", "physics"]),
    _node("physics.force_to_acceleration", "Force ÷ Mass", "Physics", "Compute acceleration from a net force and positive mass using a = F/m.", "force_to_acceleration", {}, inputs=[_port("force", "Force", "force", required=True), _port("mass", "Mass", "mass", required=True)], outputs=[_port("acceleration", "Acceleration", "acceleration")], tags=["newton's second law", "force", "mass", "acceleration", "physics"]),
    _node("physics.kinematic_path", "Constant Acceleration Path", "Physics", "Compute and draw x(t)=x₀+vₓt+½aₓt² and y(t)=y₀+vᵧt+½aᵧt². Typed inputs use SI units (m, m/s, m/s²) and map one meter to one Manim scene unit; connected values override scalar defaults.", "kinematic_path", {"x0": _p("number", 0, min=-20, max=20), "y0": _p("number", 0, min=-12, max=12), "vx": _p("number", 2, min=-30, max=30), "vy": _p("number", 0, min=-30, max=30), "ax": _p("number", 0, min=-30, max=30), "ay": _p("number", -9.81, min=-30, max=30), "duration": _p("number", 2, min=0.05, max=60), "color": COLOR}, inputs=[_port("position", "Initial Position · m", "position"), _port("velocity", "Initial Velocity · m/s", "velocity"), _port("acceleration", "Acceleration · m/s²", "acceleration")], tags=["kinematics", "constant acceleration", "velocity", "acceleration", "position", "trajectory", "physics"]),
    _node("physics.oscillation_path", "Harmonic Oscillation Path", "Physics", "Compute a one-dimensional simple harmonic trajectory x(t)=x₀+A cos(2πft+φ) with constant frequency.", "oscillation_path", {"center_x": _p("number", 0, min=-12, max=12), "center_y": _p("number", 0, min=-8, max=8), "amplitude": _p("number", 1, min=0.05, max=8), "frequency": _p("number", 1, min=0.05, max=10), "phase": _p("number", 0, min=-6.3, max=6.3), "duration": _p("number", 4, min=0.1, max=60), "color": COLOR}, tags=["oscillation", "harmonic", "simple harmonic motion", "frequency", "amplitude", "physics"]),
    _node("physics.spring_path", "Mass Spring Path", "Physics", "Animate a frictionless one-dimensional spring-mass oscillator with ω=√(k/m) and x(t)=xₑq+x₀ cos(ωt)+(v₀/ω)sin(ωt). Uses SI units and one meter per scene unit.", "spring_path", {"spring_constant": _p("number", 8, min=0.01, max=1000), "displacement": _p("number", 1, min=-8, max=8), "initial_velocity": _p("number", 0, min=-30, max=30), "center_x": _p("number", 0, min=-12, max=12), "center_y": _p("number", 0, min=-8, max=8), "duration": _p("number", 4, min=0.1, max=60), "color": COLOR}, inputs=[_port("mass", "Mass · kg", "mass", required=True)], tags=["spring", "mass spring", "hooke's law", "stiffness", "oscillation", "simple harmonic motion", "physics"]),

    _node("animation.create", "Create", "Animation", "Draw an outline object into the scene.", "create", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["draw", "reveal"]),
    _node("animation.write", "Write", "Animation", "Write text or a formula into the scene.", "write", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["text", "reveal"]),
    _node("animation.fade_in", "Fade In", "Animation", "Fade an object into view.", "fade_in", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["appear", "opacity"]),
    _node("animation.fade_out", "Fade Out", "Animation", "Fade an object out of view.", "fade_out", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["disappear", "opacity"]),
    _node("animation.grow", "Grow From Center", "Animation", "Scale an object up from its center.", "grow", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["appear", "scale"]),
    _node("animation.rotate", "Rotate", "Animation", "Rotate an object by an angle in radians.", "rotate", {"angle": _p("number", 1.57, min=-25.13, max=25.13)}, inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["turn", "rotation"]),
    _node("animation.scale", "Scale", "Animation", "Scale an object by a positive factor.", "scale", {"factor": _p("number", 1.5, min=0.05, max=10)}, inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["resize", "transform"]),
    _node("animation.shift", "Shift", "Animation", "Move an object by an x and y offset.", "shift", {"x": _p("number", 1, min=-12, max=12), "y": _p("number", 0, min=-8, max=8)}, inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["move", "translate"]),
    _node("animation.move_to", "Move To", "Animation", "Move an object to an x and y position.", "move_to", {"x": _p("number", 2, min=-12, max=12), "y": _p("number", 0, min=-8, max=8)}, inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["move", "position"]),
    _node("animation.indicate", "Pulse", "Animation", "Make an object grow and change color for a moment, to draw attention to it.", "indicate", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["highlight", "emphasis"]),
    _node("animation.wiggle", "Wiggle", "Animation", "Wiggle an object to draw attention to it.", "wiggle", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["emphasis", "motion"]),
    _node("animation.flash", "Flash", "Animation", "Flash a ring around an object.", "flash", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["emphasis", "highlight"]),
    _node("animation.circumscribe", "Outline Briefly", "Animation", "Draw a temporary outline around an object.", "circumscribe", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["outline", "highlight"]),
    _node("animation.uncreate", "Erase", "Animation", "Take an object away by undrawing its outline. The reverse of Create.", "uncreate", inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["erase", "disappear"]),
    _node("animation.transform", "Transform", "Animation", "Morph one object into another.", "transform", parameters={}, inputs=[_port("object", "Object", "mobject", required=True), _port("target", "Target", "mobject", required=True)], outputs=[_port("animation", "Animation", "animation")], tags=["morph", "replace"]),
    _node("animation.replacement_transform", "Transform and Replace", "Animation", "Morph one object into another and replace the source with the target object in the scene.", "replacement_transform", parameters={}, inputs=[_port("object", "Object", "mobject", required=True), _port("target", "Target", "mobject", required=True)], outputs=[_port("animation", "Animation", "animation")], tags=["morph", "replace", "substitute"]),
    _node("animation.transform_matching_tex", "Transform Matching Math Terms", "Animation", "Match identical MathTex subparts while transforming an equation term by term.", "transform_matching_tex", parameters={}, inputs=[_port("object", "Source Equation", "mobject", required=True), _port("target", "Target Equation", "mobject", required=True)], outputs=[_port("animation", "Animation", "animation")], tags=["matching", "equation", "term by term", "calculus", "algebra"], subcategory="Math Transforms"),
    _node("animation.apply_matrix", "Apply Matrix", "Animation", "Animate a bounded two-dimensional matrix across a grid and any vectors grouped with it.", "apply_matrix", {"matrix": _p("matrix", [[1, 1], [0, 1]], min_rows=2, max_rows=2, min_cols=2, max_cols=2, min_value=-5, max_value=5)}, inputs=MOBJECT_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["matrix", "linear transformation", "grid", "basis vectors"], subcategory="Linear Transformations"),
    _node("animation.animate_tracker", "Animate Number Tracker", "Animation", "Change a connected Number Tracker to a new value over time. Everything that follows it moves along.", "animate_tracker", {"target_value": _p("number", 2, min=-10, max=10)}, inputs=TRACKER_INPUT, outputs=[_port("animation", "Animation", "animation")], tags=["animate", "tracker", "reactive", "calculus"], subcategory="Trackers"),
    _node("animation.move_along_path", "Move Along Path", "Animation", "Move an object along a path. Projectile paths use the analytic constant-gravity position equations; timeline duration controls playback speed.", "move_along_path", parameters={}, inputs=[_port("object", "Object", "mobject", required=True), _port("path", "Path", "mobject", required=True)], outputs=[_port("animation", "Animation", "animation")], tags=["path", "motion", "projectile", "gravity", "trajectory", "physics", "acceleration"]),
    _node("animation.wait", "Wait", "Animation", "Hold the current frame for the timeline duration.", "wait", parameters={}, inputs=[], outputs=[_port("animation", "Animation", "animation")], tags=["pause", "delay"]),
    _node("control.delay", "Delay", "Control", "Pause playback for this timeline event's duration before later events begin.", "wait", parameters={}, inputs=[], outputs=[_port("animation", "Animation", "animation")], tags=["pause", "delay", "wait"]),
    _node("control.verify_expression", "Verify Expression", "Control", "Check equivalence, derivatives, integrals, and limits with explicit assumptions. Connect a Function Graph to check the expression it actually plots.", "control_verify_expression", {
        "operation": _p("enum", "derivative", options=["equivalent", "derivative", "derivative_at", "antiderivative", "definite_integral", "limit"]),
        "expression": _p("expression", "x**3", max_length=120),
        "expected": _p("expression", "3*x**2", max_length=120),
        "domain": _p("enum", "real", options=["real", "integer", "complex"]),
        "assumption": _p("enum", "none", options=["none", "positive", "nonnegative", "nonzero"]),
        "restrict_interval": _p("boolean", False),
        "interval": _p("vector", [-1, 1], min_value=-1000000, max_value=1000000),
        "point": _p("number", 0, min=-1000000, max=1000000),
        "direction": _p("enum", "both", options=["both", "left", "right"]),
        "allow_inconclusive": _p("boolean", False),
    }, inputs=[_port("function", "Function Expression", "symbolic_expression")],
        outputs=[], tags=["symbolic proof", "verify math", "equivalence", "derivative", "integral", "limit"]),
    _node("control.verify_point", "Verify Point Placement", "Control",
          "Check whether the authored dot center is inside a circle or on a line segment before animation.",
          "control_verify_point", {}, inputs=[_port("point", "Dot Center", "geometry_point", required=True),
                                               _port("reference", "Circle or Line", "geometry_reference", required=True)],
          outputs=[], tags=["geometry verification", "containment", "point on line", "coordinates"]),
    _node("control.verify_tangent", "Verify Tangent Alignment", "Control",
          "Check whether a Line segment touches a Function Graph at the chosen x and matches its finite two-sided slope. The graph needs an explicit Axes or Number Plane block.",
          "control_verify_tangent", {"at_x": _p("number", 0, min=-10, max=10),
                                     "allow_inconclusive": _p("boolean", False)},
          inputs=[_port("function", "Function Expression", "symbolic_expression", required=True),
                  _port("line", "Line Segment", "tangent_segment", required=True)],
          outputs=[], tags=["verify tangent", "tangent alignment", "tangent line", "derivative", "check slope"]),
    _node("control.verify_matrix", "Verify Matrix Result", "Control",
          "Check the exact result of a connected matrix diagram. Enter a matrix, a column vector, or a one-cell scalar using integers, decimals, or fractions.",
          "control_verify_matrix", {
              "expected": _p("text_matrix", [["2", "0"], ["1", "1"]], min_rows=1, max_rows=2,
                             min_cols=1, max_cols=2, max_length=40),
          }, inputs=[_port("calculation", "Matrix Calculation", "matrix_calculation", required=True)],
          outputs=[], tags=["verify matrix", "exact matrix result", "determinant", "inverse", "rank", "linear system"]),
    _node("control.verify_force", "Verify Newton’s Second Law", "Control",
          "Check that a constant net force equals mass times acceleration in SI units.",
          "control_verify_force", {"allow_inconclusive": _p("boolean", False)},
          inputs=[_port("force", "Net Force · N", "force", required=True), _port("mass", "Mass · kg", "mass", required=True),
                  _port("acceleration", "Acceleration · m/s²", "acceleration", required=True)],
          outputs=[], tags=["verify physics", "newton's second law", "net force equals mass times acceleration"]),
    _node("control.verify_path_position", "Verify Path Position", "Control",
          "Check the predicted (x, y) position of a connected analytic motion path at a physical time, in meters. Tolerance is the maximum Euclidean distance from the expected position.",
          "control_verify_path_position", {
              "time": _p("number", 0, min=0, max=10000),
              "expected": _p("vector", [0, 0], min_value=-1000000, max_value=1000000),
              "tolerance": _p("number", 0.001, min=0.000000001, max=1),
              "allow_inconclusive": _p("boolean", False),
          }, inputs=[_port("trajectory", "Analytic Trajectory", "analytic_trajectory", required=True)], outputs=[],
          tags=["verify physics", "verify trajectory", "motion at time", "projectile position", "check kinematics",
                "harmonic position", "spring position"]),
    _node("control.sequence", "Sequence", "Control", "Declare an ordered sequence of at least two animation blocks. Their timeline events must run in input order without overlap.", "control_sequence", parameters={}, inputs=[_port("steps", "Steps", "animation", required=True, multiple=True)], outputs=[], tags=["sequence", "order", "serial", "timeline"]),
    _node("control.parallel", "Parallel", "Control", "Declare animations that play together. All connected timeline events must have the same start time.", "control_parallel", parameters={}, inputs=[_port("animations", "Animations", "animation", required=True, multiple=True)], outputs=[], tags=["parallel", "simultaneous", "concurrent", "timeline"]),
    _node("control.repeat", "Repeat", "Control", "Repeat a transient emphasis animation the selected number of times within its timeline duration.", "control_repeat", {"count": _p("integer", 2, min=2, max=12)}, inputs=[_port("animation", "Animation", "animation", required=True)], outputs=[], tags=["repeat", "loop", "cycle", "emphasis"]),
]

from .catalog import presentation
from .catalog.algebra import ALGEBRA_COMPONENTS, ALGEBRA_MANIM_SYMBOLS, ALGEBRA_PRESENTATION, VERIFIABLE_MATRIX_KINDS
from .catalog.animation import ANIMATION_COMPONENTS, ANIMATION_MANIM_SYMBOLS, ANIMATION_PRESENTATION, ANIMATION_TAGGED_FILES
from .catalog.expansion import EXPANDED_MANIM_SYMBOLS, EXPANSION_COMPONENTS, EXPANSION_PRESENTATION
from .catalog.network import NETWORK_COMPONENTS, NETWORK_MANIM_SYMBOLS, NETWORK_PRESENTATION
from .catalog.physics import PHYSICS_COMPONENTS, PHYSICS_FAMILY_PRESENTATION, PHYSICS_MANIM_SYMBOLS
from .catalog.plotting import PLOTTING_COMPONENTS, PLOTTING_MANIM_SYMBOLS, PLOTTING_PRESENTATION
from .catalog.reactive import REACTIVE_COMPONENTS, REACTIVE_MANIM_SYMBOLS, REACTIVE_PRESENTATION
from .catalog.statistics import STATISTICS_COMPONENTS, STATISTICS_MANIM_SYMBOLS, STATISTICS_PRESENTATION
from .catalog.text import TEXT_COMPONENTS, TEXT_MANIM_SYMBOLS, TEXT_PRESENTATION
from .catalog.three_d import THREE_D_COMPONENTS, THREE_D_MANIM_SYMBOLS, THREE_D_PRESENTATION

COMPONENTS.extend(EXPANSION_COMPONENTS)
COMPONENTS.extend(TEXT_COMPONENTS)
COMPONENTS.extend(PLOTTING_COMPONENTS)
COMPONENTS.extend(STATISTICS_COMPONENTS)
COMPONENTS.extend(NETWORK_COMPONENTS)
COMPONENTS.extend(THREE_D_COMPONENTS)
COMPONENTS.extend(ALGEBRA_COMPONENTS)
COMPONENTS.extend(ANIMATION_COMPONENTS)
COMPONENTS.extend(REACTIVE_COMPONENTS)
COMPONENTS.extend(PHYSICS_COMPONENTS)

MANIM_DOC_SYMBOLS: dict[str, tuple[str, ...]] = {
    "geometry.circle": ("Circle",), "geometry.square": ("Square",),
    "geometry.rectangle": ("Rectangle",), "geometry.triangle": ("Triangle",),
    "geometry.polygon": ("Polygon",), "geometry.line": ("Line",),
    "geometry.arrow": ("Arrow",), "geometry.vector": ("Vector",),
    "geometry.dot": ("Dot",), "geometry.axes": ("Axes",),
    "geometry.number_plane": ("NumberPlane",), "geometry.function_graph": ("Axes.plot", "FunctionGraph"),
    "typography.text": ("Text",), "typography.formula": ("MathTex",),
    "algebra.matrix": ("Matrix",), "geometry.ellipse": ("Ellipse",),
    "typography.math_terms": ("MathTex",),
    "algebra.basis_scene": ("NumberPlane", "Vector"),
    "reactive.scalar_tracker": ("ValueTracker",),
    "reactive.point_on_graph": ("always_redraw", "Dot", "CoordinateSystem.c2p"),
    "reactive.secant_line": ("always_redraw", "Line", "CoordinateSystem.c2p"),
    "geometry.arc": ("Arc",), "geometry.regular_polygon": ("RegularPolygon",),
    "geometry.star": ("Star",), "geometry.brace": ("Brace",),
    "geometry.surrounding_rectangle": ("SurroundingRectangle",),
    "geometry.group": ("Group", "VGroup"),
    "physics.kinematic_path": ("ParametricFunction",),
    "physics.oscillation_path": ("ParametricFunction",),
    "physics.spring_path": ("ParametricFunction",),
    "animation.create": ("Create",),
    "animation.write": ("Write",), "animation.fade_in": ("FadeIn",),
    "animation.fade_out": ("FadeOut",), "animation.grow": ("GrowFromCenter",),
    "animation.rotate": ("Rotate",), "animation.scale": ("Mobject.scale",),
    "animation.shift": ("Mobject.shift",), "animation.move_to": ("Mobject.move_to",),
    "animation.indicate": ("Indicate",), "animation.wiggle": ("Wiggle",),
    "animation.flash": ("Flash",), "animation.circumscribe": ("Circumscribe",),
    "animation.uncreate": ("Uncreate",), "animation.transform": ("Transform",),
    "animation.replacement_transform": ("ReplacementTransform",),
    "animation.transform_matching_tex": ("TransformMatchingTex",),
    "animation.apply_matrix": ("ApplyMatrix",),
    "animation.animate_tracker": ("ValueTracker.animate", "ValueTracker.set_value"),
    "animation.move_along_path": ("MoveAlongPath",), "animation.wait": ("Wait",),
}
MANIM_DOC_SYMBOLS.update(EXPANDED_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(TEXT_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(PLOTTING_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(STATISTICS_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(NETWORK_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(THREE_D_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(ALGEBRA_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(ANIMATION_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(REACTIVE_MANIM_SYMBOLS)
MANIM_DOC_SYMBOLS.update(PHYSICS_MANIM_SYMBOLS)

MANIM_TAGGED_SOURCE_FILES = {
    **ANIMATION_TAGGED_FILES,
    "Arrow": "manim/mobject/geometry/line.py",
    "DashedLine": "manim/mobject/geometry/line.py",
    "ThreeDAxes": "manim/mobject/graphing/coordinate_systems.py",
    "Dot3D": "manim/mobject/three_d/three_dimensions.py",
    **{symbol: "manim/mobject/three_d/three_dimensions.py" for symbol in ("Line3D", "Arrow3D", "Prism", "Sphere", "Cone", "Cylinder", "Torus")},
    **{f"ThreeDScene.{method}": "manim/scene/three_d_scene.py" for method in (
        "set_camera_orientation", "move_camera", "begin_ambient_camera_rotation", "stop_ambient_camera_rotation",
        "add_fixed_in_frame_mobjects", "add_fixed_orientation_mobjects",
    )},
    "Graph": "manim/mobject/graph.py",
    "DiGraph": "manim/mobject/graph.py",
    "MathTex": "manim/mobject/text/tex_mobject.py",
    "NumberPlane": "manim/mobject/graphing/coordinate_systems.py",
    "Vector": "manim/mobject/geometry/line.py",
    "ValueTracker": "manim/mobject/value_tracker.py",
    "ValueTracker.animate": "manim/mobject/mobject.py",
    "ValueTracker.set_value": "manim/mobject/value_tracker.py",
    "always_redraw": "manim/animation/updaters/mobject_update_utils.py",
    "TracedPath": "manim/animation/changing.py",
    "ValueTracker.get_value": "manim/mobject/value_tracker.py",
    "Axes.point_to_coords": "manim/mobject/graphing/coordinate_systems.py",
    "Mobject.add_updater": "manim/mobject/mobject.py",
    "Dot": "manim/mobject/geometry/arc.py",
    "CoordinateSystem.c2p": "manim/mobject/graphing/coordinate_systems.py",
    "Line": "manim/mobject/geometry/line.py",
    "TransformMatchingTex": "manim/animation/transform_matching_parts.py",
    "ApplyMatrix": "manim/animation/transform.py",
    "Text": "manim/mobject/text/text_mobject.py",
    "MarkupText": "manim/mobject/text/text_mobject.py",
    "BulletedList": "manim/mobject/text/text_mobject.py",
    "Paragraph": "manim/mobject/text/text_mobject.py",
    "Title": "manim/mobject/text/tex_mobject.py",
    "DecimalNumber": "manim/mobject/text/numbers.py",
    "Integer": "manim/mobject/text/numbers.py",
    "Code": "manim/mobject/text/code_mobject.py",
    "Matrix": "manim/mobject/matrix.py",
    "Table": "manim/mobject/table.py",
    "MathTable": "manim/mobject/table.py",
    "MobjectTable": "manim/mobject/table.py",
    "BraceLabel": "manim/mobject/svg/brace.py",
    "Underline": "manim/mobject/geometry/shape_matchers.py",
    "NumberLine": "manim/mobject/graphing/number_line.py",
    "BarChart": "manim/mobject/graphing/probability.py",
    "Sector": "manim/mobject/geometry/arc.py",
    "BraceBetweenPoints": "manim/mobject/svg/brace.py",
    "Polygon": "manim/mobject/geometry/polygram.py",
    "VGroup": "manim/mobject/types/vectorized_mobject.py",
    "Axes.get_x_axis_label": "manim/mobject/graphing/coordinate_systems.py",
    "Axes.get_y_axis_label": "manim/mobject/graphing/coordinate_systems.py",
    "Mobject.next_to": "manim/mobject/mobject.py",
    "Mobject.to_edge": "manim/mobject/mobject.py",
    "Mobject.__getitem__": "manim/mobject/mobject.py",
    "VMobject.set_fill": "manim/mobject/types/vectorized_mobject.py",
    "VMobject.set_opacity": "manim/mobject/types/vectorized_mobject.py",
    "VGroup.arrange": "manim/mobject/mobject.py",
    "VMobject.point_from_proportion": "manim/mobject/types/vectorized_mobject.py",
    "VMobject.set_points_as_corners": "manim/mobject/types/vectorized_mobject.py",
    "Matrix.get_entries": "manim/mobject/matrix.py",
    "NumberLine.number_to_point": "manim/mobject/graphing/number_line.py",
    "FunctionGraph": "manim/mobject/graphing/functions.py",
    "ImplicitFunction": "manim/mobject/graphing/functions.py",
    "ParametricFunction": "manim/mobject/graphing/functions.py",
    "Axes.plot": "manim/mobject/graphing/coordinate_systems.py",
    "Axes.plot_line_graph": "manim/mobject/graphing/coordinate_systems.py",
    "Axes.c2p": "manim/mobject/graphing/coordinate_systems.py",
    "Axes.get_area": "manim/mobject/graphing/coordinate_systems.py",
    "Axes.get_riemann_rectangles": "manim/mobject/graphing/coordinate_systems.py",
    "Axes.get_secant_slope_group": "manim/mobject/graphing/coordinate_systems.py",
    "ComplexPlane": "manim/mobject/graphing/coordinate_systems.py",
    "PolarPlane": "manim/mobject/graphing/coordinate_systems.py",
    "PolarPlane.polar_to_point": "manim/mobject/graphing/coordinate_systems.py",
    "ArrowVectorField": "manim/mobject/vector_field.py",
    "StreamLines": "manim/mobject/vector_field.py",
    "Surface": "manim/mobject/three_d/three_dimensions.py",
}

for _component in COMPONENTS:
    if _component["id"] == "reactive.scalar_tracker":
        _component["outputs"] = [{**port, "capabilities": ["mutable_tracker"]} for port in _component["outputs"]]
    elif _component["id"] == "animation.animate_tracker":
        _component["inputs"] = [{**port, "requiresCapabilities": ["mutable_tracker"]} for port in _component["inputs"]]
    elif _component["id"] == "geometry.function_graph":
        # "function_graph": the mobject is an Axes.plot graph that keeps its underlying_function.
        _component["outputs"] = [*({**port, "capabilities": [*port.get("capabilities", []), "function_graph"]}
                                   if port["id"] == "object" else port for port in _component["outputs"]),
                                 _port("expression", "Function Expression", "symbolic_expression")]
    elif _component["id"] == "geometry.dot":
        _component["outputs"] = [*_component["outputs"], _port("point", "Dot Center", "geometry_point")]
    elif _component["id"] in {"geometry.circle", "geometry.line"}:
        _component["outputs"] = [*_component["outputs"], _port("reference", "Geometry", "geometry_reference")]
        if _component["id"] == "geometry.line":
            _component["outputs"].append(_port("line", "Line Segment", "tangent_segment"))
    elif _component["kind"] in VERIFIABLE_MATRIX_KINDS:
        _component["outputs"] = [*_component["outputs"], _port("calculation", "Matrix Calculation", "matrix_calculation")]
    elif _component["kind"] in ANALYTIC_PATH_KINDS:
        _component["outputs"] = [*_component["outputs"], _port("trajectory", "Analytic Trajectory", "analytic_trajectory")]
    # Copy ports before enriching them: some base definitions share a port template.
    if _component["executionBehavior"] == "animation" and not _component["kind"].startswith("camera_"):
        _component["outputs"] = [
            {**port, "capabilities": [*port.get("capabilities", []), "groupable_animation"]}
            if port["type"] == "animation" else port for port in _component["outputs"]
        ]
    if _component["id"] in {"geometry.arrow", "geometry.vector"}:
        _component["outputs"] = [
            {**port, "capabilities": [*port.get("capabilities", []), "straight_arrow"]}
            if port["type"] == "mobject" else port for port in _component["outputs"]
        ]
    _symbols = MANIM_DOC_SYMBOLS.get(_component["id"], ())
    _component["manimSymbols"] = list(_symbols)
    _component["supportedManimVersions"] = ["0.21.0"]
    if _component["id"] == "control.delay":
        _component["compatibilityAliasOf"] = "animation.wait"
    _component["documentationRefs"] = [f"manim://{symbol}" for symbol in _symbols] or [
        f"repo://docs/NODE_SCHEMA.md#{_component['id']}"
    ]
    tagged_refs = sorted({
        f"https://github.com/ManimCommunity/manim/blob/v0.21.0/{MANIM_TAGGED_SOURCE_FILES[symbol]}"
        for symbol in _symbols if symbol in MANIM_TAGGED_SOURCE_FILES
    })
    _component["documentationRefs"].extend(tagged_refs)

# Editor presentation overrides for the blocks defined in this module (see app/catalog/presentation.py).
BASE_PRESENTATION: dict[str, dict[str, Any]] = {
    "geometry.triangle": {"parameters": {"size": {"help": "Diameter of the circle through the three corners."}}},
    "geometry.vector": {"parameters": {
        "x": {"label": "x component", "help": "Horizontal component. The vector is drawn from the origin.", "group": "Shape"},
        "y": {"label": "y component", "help": "Vertical component. The vector is drawn from the origin.", "group": "Shape"}}},
    "geometry.dot": {"summary": ["x", "y"], "parameters": {"radius": {"label": "Dot size", "help": "Radius of the dot."}}},
    "geometry.axes": {"summary": ["x_min", "x_max"], "parameters": {
        "x_min": {"help": "Smallest x shown on the axis."}, "x_max": {"help": "Largest x shown on the axis."},
        "y_min": {"help": "Smallest y shown on the axis."}, "y_max": {"help": "Largest y shown on the axis."},
        "color": {"help": "Color of the axes."}}},
    "geometry.number_plane": {"summary": ["x_min", "x_max"], "parameters": {
        "x_min": {"help": "Smallest x shown on the plane."}, "x_max": {"help": "Largest x shown on the plane."},
        "y_min": {"help": "Smallest y shown on the plane."}, "y_max": {"help": "Largest y shown on the plane."},
        "color": {"help": "Color of the grid lines."}}},
    "geometry.function_graph": {"parameters": {
        "x_min": {"help": "Left end of the plotted interval.", "unit": "axis units"},
        "x_max": {"help": "Right end of the plotted interval.", "unit": "axis units"},
        "discontinuities": {"label": "Discontinuities", "help": "X-values to skip where the function is undefined or has a jump.",
                            "group": "Math", "unit": "axis units"}}},
    "geometry.arc": {"parameters": {"angle": {"label": "Sweep", "help": "Angle the arc covers, anticlockwise from its start angle."}}},
    "geometry.regular_polygon": {"parameters": {"radius": {"help": "Distance from the center to each corner."}}},
    "geometry.star": {"parameters": {
        "outer_radius": {"help": "Distance from the center to the outer points."},
        "inner_radius": {"help": "Distance from the center to the inner corners. Must be smaller than the outer radius."}}},
    "geometry.brace": {"parameters": {"direction": {"help": "Side of the object the brace sits on."}}},
    "geometry.surrounding_rectangle": {"parameters": {"buff": {"label": "Padding", "help": "Space between the object and the rectangle."}}},
    "reactive.scalar_tracker": {"parameters": {
        "value": {"label": "Starting value", "help": "Value of the tracker before any animation changes it.", "group": "Math"}}},
    "reactive.point_on_graph": {"parameters": {
        "expression": {"help": "Function of x that the point stays on. You can use + - * / ^, pi, e, sin, cos, tan, exp, ln, sqrt and abs."},
        "radius": {"label": "Dot size", "help": "Radius of the dot."}}},
    "reactive.secant_line": {"parameters": {
        "delta": {"label": "Run", "help": "Horizontal distance from the tracked x to the secant's second point."}}},
    "physics.projectile_path": {"parameters": {
        "speed": {"label": "Launch speed", "help": "Speed of the projectile at launch."},
        "angle_degrees": {"label": "Launch angle", "help": "Angle above the horizontal at launch."}}},
    "physics.position": {"parameters": {
        "x": {"help": "Horizontal position.", "unit": "m", "group": "Physics"},
        "y": {"help": "Vertical position.", "unit": "m", "group": "Physics"}}},
    "physics.velocity": {"parameters": {
        "x": {"help": "Horizontal velocity; positive is to the right.", "unit": "m/s", "group": "Physics"},
        "y": {"help": "Vertical velocity; positive is upward.", "unit": "m/s", "group": "Physics"}}},
    "physics.acceleration": {"parameters": {
        "x": {"help": "Horizontal acceleration; positive is to the right.", "unit": "m/s²", "group": "Physics"},
        "y": {"help": "Vertical acceleration; positive is upward.", "unit": "m/s²", "group": "Physics"}}},
    "physics.force": {"parameters": {
        "x": {"help": "Horizontal force; positive is to the right.", "unit": "N", "group": "Physics"},
        "y": {"help": "Vertical force; positive is upward.", "unit": "N", "group": "Physics"}}},
    "physics.kinematic_path": {"summary": ["duration"], "parameters": {
        "x0": {"visibleWhen": {"inputConnected": "position", "is": False}},
        "y0": {"visibleWhen": {"inputConnected": "position", "is": False}},
        "vx": {"visibleWhen": {"inputConnected": "velocity", "is": False}},
        "vy": {"visibleWhen": {"inputConnected": "velocity", "is": False}},
        "ax": {"visibleWhen": {"inputConnected": "acceleration", "is": False}},
        "ay": {"visibleWhen": {"inputConnected": "acceleration", "is": False}}}},
    "animation.rotate": {"parameters": {"angle": {"help": "How far the object turns; positive is anticlockwise.", "group": "Options"}}},
    "animation.scale": {"parameters": {"factor": {"group": "Options"}}},
    "animation.shift": {"parameters": {
        "x": {"label": "Shift x", "help": "Distance moved to the right; negative moves left."},
        "y": {"label": "Shift y", "help": "Distance moved up; negative moves down."}}},
    "animation.move_to": {"parameters": {
        "x": {"label": "Target x", "help": "Horizontal position the object's center moves to."},
        "y": {"label": "Target y", "help": "Vertical position the object's center moves to."}}},
    "control.verify_expression": {"summary": ["operation", "expected"], "parameters": {
        "expression": {"help": "Expression to check, as a function of x. Hidden when a Function Graph supplies it.", "group": "Check",
                       "visibleWhen": {"inputConnected": "function", "is": False}},
        "interval": {"visibleWhen": {"parameter": "restrict_interval", "equals": [True]}},
        "point": {"visibleWhen": {"parameter": "operation", "equals": ["limit", "derivative_at"]}},
        "direction": {"label": "Approach from", "help": "Side from which x approaches the limit point.", "group": "Check",
                      "optionLabels": {"both": "Both sides", "left": "The left", "right": "The right"},
                      "visibleWhen": {"parameter": "operation", "equals": ["limit"]}}}},
    "control.verify_tangent": {"parameters": {
        "at_x": {"help": "x-value of the claimed point of tangency, in the graph's units.", "group": "Check"}}},
}
presentation.attach(COMPONENTS, {
    **BASE_PRESENTATION, **EXPANSION_PRESENTATION, **TEXT_PRESENTATION, **PLOTTING_PRESENTATION, **STATISTICS_PRESENTATION,
    **NETWORK_PRESENTATION, **THREE_D_PRESENTATION, **ALGEBRA_PRESENTATION, **ANIMATION_PRESENTATION, **REACTIVE_PRESENTATION,
    **PHYSICS_FAMILY_PRESENTATION,
})

COMPONENT_BY_ID = {component["id"]: component for component in COMPONENTS}


def missing_port_capabilities(output: dict[str, Any], input_port: dict[str, Any]) -> list[str]:
    return sorted(set(input_port.get("requiresCapabilities", ())) - set(output.get("capabilities", ())))


def qualifying_component_count() -> int:
    return sum(1 for component in COMPONENTS if "compatibilityAliasOf" not in component)


def list_components(category: str | None = None) -> list[dict[str, Any]]:
    if category:
        return [component for component in COMPONENTS if component["category"].casefold() == category.casefold()]
    return list(COMPONENTS)


def search_components(query: str, limit: int = 8) -> list[dict[str, Any]]:
    terms = {term.casefold() for term in query.split() if term.strip()}
    if not terms:
        return []
    ranked: list[tuple[float, dict[str, Any], list[str]]] = []
    for component in COMPONENTS:
        searchable = " ".join([
            component["id"], component["name"], component["category"], component.get("subcategory", ""),
            component["description"], *component["tags"],
        ]).casefold()
        words = set(searchable.replace(".", " ").replace("_", " ").split())
        matched = sorted(term for term in terms if term in words or term in searchable)
        score = sum(3 if term in component["name"].casefold() else 2 if term in component["tags"] else 1 for term in matched)
        if score:
            ranked.append((score / max(len(terms), 1), component, matched))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    return [{"score": round(score, 3), "component": component, "matchedTerms": matched} for score, component, matched in ranked[:limit]]
