from __future__ import annotations

from typing import Any

from .builders import _node, _p, _port

_COOL = _p("color", "#58a6ff")
_WARM = _p("color", "#f1c27d")
_SCALE = _p("number", 0.3, min=0.002, max=3)
_GRAVITY = _p("number", 9.81, min=0.01, max=30)
_ORIGIN = _p("vector", [0, 0], min_value=-8, max_value=8)


def _in(kind: str, label: str, *, handle: str | None = None, required: bool = True) -> dict[str, Any]:
    return _port(handle or kind, label, kind, required=required)


_MASS = _in("mass", "Mass · kg")
_VELOCITY = _in("velocity", "Velocity · m/s")
_FORCE = _in("force", "Force · N")
_IMPULSE = _in("impulse", "Impulse · N·s")
_FORCES = _port("forces", "Applied Forces · N", "force", required=True, multiple=True)
_TIME = _in("tracker", "Time Tracker · s", handle="time")
_AXES = _port("axes", "2D Axes", "mobject", required=True, requires_capabilities=["two_dimensional_axes"])
QUANTITY_LABELS = {"force": "Force · N", "velocity": "Velocity · m/s", "acceleration": "Acceleration · m/s²",
                   "momentum": "Momentum · kg·m/s", "impulse": "Impulse · N·s"}


def _mechanics(id: str, name: str, description: str, tags: list[str], subcategory: str,
               parameters: dict[str, Any] | None = None, inputs: list[dict[str, Any]] | None = None,
               output: tuple[str, str] | None = None) -> dict[str, Any]:
    return _node(f"physics.{id}", name, "Physics", description, f"mechanics_{id}", parameters,
                 inputs=inputs, outputs=[_port(output[0], output[1], output[0])] if output else None,
                 tags=tags, subcategory=subcategory)


PHYSICS_COMPONENTS = [
    _mechanics("net_force", "Net Force", "Add the vectors of the connected forces. Send the resultant to a quantity arrow or Force ÷ Mass.",
               ["sum forces", "resultant force", "vector addition"], "Forces and Work", inputs=[_FORCES], output=("force", "Net Force · N")),
    _mechanics("force_diagram", "Free Body Diagram", "Draw the connected force arrows from one body, with numbers and magnitudes in newtons.",
               ["free body", "applied forces", "force vectors"], "Forces and Work",
               {"origin": _ORIGIN, "scale": _SCALE}, [_FORCES]),
    _mechanics("quantity_arrow", "Physical Quantity Arrow", "Draw one connected physical quantity with its magnitude, units, and scale.",
               ["vector arrow", "velocity vector", "acceleration vector", "resultant force", "momentum arrow", "impulse arrow"], "Forces and Work",
               {"scale": _SCALE, "origin": _ORIGIN, "color": _WARM},
               [_in(kind, label, required=False) for kind, label in QUANTITY_LABELS.items()]),
    _mechanics("momentum", "Momentum from Mass and Velocity", "Multiply mass by the velocity vector to obtain linear momentum.",
               ["p=mv", "linear momentum", "mass times velocity"], "Momentum and Energy", inputs=[_MASS, _VELOCITY], output=("momentum", QUANTITY_LABELS["momentum"])),
    _mechanics("impulse", "Impulse from Constant Force", "Multiply a constant force by the time interval to obtain impulse.",
               ["force times time", "momentum change", "impulse"], "Momentum and Energy",
               {"seconds": _p("number", 0.5, min=0.01, max=10)}, [_FORCE], ("impulse", QUANTITY_LABELS["impulse"])),
    _mechanics("impulse_to_velocity", "Velocity After Impulse", "Add the connected impulse divided by mass to the initial velocity.",
               ["final velocity", "impulse momentum theorem", "velocity change"], "Momentum and Energy",
               inputs=[_MASS, _VELOCITY, _IMPULSE], output=("velocity", QUANTITY_LABELS["velocity"])),
    _mechanics("kinetic_energy", "Kinetic Energy", "Compute translational kinetic energy, one half mass times speed squared.",
               ["motion energy", "kinetic energy", "joules"], "Momentum and Energy", inputs=[_MASS, _VELOCITY], output=("energy", "Kinetic Energy · J")),
    _mechanics("potential_energy", "Gravitational Potential Energy", "Compute gravitational energy from mass and height above the chosen zero.",
               ["potential energy", "height energy", "mgh", "joules"], "Momentum and Energy",
               {"height": _p("number", 1, min=0, max=50), "gravity": _GRAVITY}, [_MASS], ("energy", "Potential Energy · J")),
    _mechanics("energy_bar_chart", "Mechanical Energy Bars", "Compare kinetic energy, gravitational potential energy, and their sum on one joule scale.",
               ["energy chart", "mechanical energy", "energy conservation", "energy bars"], "Momentum and Energy",
               inputs=[_in("energy", "Kinetic Energy · J", handle="kinetic"), _in("energy", "Potential Energy · J", handle="potential")]),
    _mechanics("pendulum", "Small-Angle Pendulum", "Show a pendulum bob swinging with period set by gravity and length. Animate the time tracker to advance it.",
               ["oscillation", "simple pendulum", "swing", "period"], "Motion and Oscillation",
               {"length": _p("number", 2, min=0.3, max=3.5), "amplitude_degrees": _p("number", 16, min=1, max=25),
                "gravity": _GRAVITY, "color": _WARM}, [_TIME]),
    _mechanics("spring_mass_diagram", "Spring and Mass Diagram", "Draw a spring and mass at the connected displacement. The dashed mark shows the rest position.",
               ["coil", "hooke's law", "spring extension", "mass spring"], "Motion and Oscillation",
               {"rest_length": _p("number", 3, min=1, max=5), "coils": _p("integer", 9, min=4, max=16), "color": _COOL},
               [_in("tracker", "Displacement Tracker · m", handle="displacement")]),
    _mechanics("collision_diagram", "Elastic Collision Diagram", "Compare the before and after velocities in a one-dimensional elastic collision using the horizontal components.",
               ["elastic collision", "conserve momentum", "before after", "conserve kinetic energy"], "Momentum and Energy",
               {"velocity_scale": _p("number", 0.45, min=0.02, max=2)},
               [_in("mass", "Mass A · kg", handle="mass_a"), _in("mass", "Mass B · kg", handle="mass_b"),
                _in("velocity", "Velocity A · m/s", handle="velocity_a"), _in("velocity", "Velocity B · m/s", handle="velocity_b")]),
    _mechanics("kinematics_time_plot", "Kinematics Time Plot", "Plot a position, velocity, or acceleration component versus time. Connected quantities override the defaults.",
               ["position time graph", "velocity time graph", "acceleration time graph", "motion graph"], "Motion and Oscillation",
               {"quantity": _p("enum", "position", options=["position", "velocity", "acceleration"]),
                "component": _p("enum", "x", options=["x", "y"]), "duration": _p("number", 3, min=0.1, max=15), "color": _COOL},
               [_AXES, _in("position", "Initial Position · m", required=False), {**_VELOCITY, "required": False},
                _in("acceleration", "Constant Acceleration · m/s²", required=False)]),
    _mechanics("projectile_measures", "Projectile Range and Height", "Measure maximum height and horizontal range for an ideal projectile launched and landing at the same height.",
               ["maximum height", "horizontal range", "level ground", "ballistic motion"], "Motion and Oscillation",
               {"speed": _p("number", 8, min=0.2, max=40), "angle_degrees": _p("number", 40, min=3, max=87), "gravity": _GRAVITY, "color": _COOL}),
    _mechanics("centripetal_diagram", "Centripetal Acceleration Diagram", "Compare tangent velocity and inward acceleration for uniform circular motion.",
               ["uniform circular motion", "tangent velocity", "centripetal acceleration", "radial acceleration"], "Motion and Oscillation",
               {"radius": _p("number", 1.8, min=0.2, max=3), "speed": _p("number", 2, min=0.1, max=15),
                "angle_degrees": _p("number", 35, min=-360, max=360), "scale": _SCALE}),
    _mechanics("inclined_plane", "Inclined Plane Forces", "Resolve weight into components parallel and perpendicular to a ramp, using a connected mass.",
               ["inclined plane", "ramp", "resolve gravity", "parallel and normal components"], "Forces and Work",
               {"angle_degrees": _p("number", 25, min=5, max=55), "gravity": _GRAVITY}, [_MASS]),
    _mechanics("constant_force_work", "Constant Force Work", "Compare force and displacement arrows and show their signed dot product in joules.",
               ["work done", "force dot displacement", "negative work", "joules"], "Forces and Work",
               {"displacement": _p("vector", [2, 1], min_value=-6, max_value=6), "force_scale": _SCALE}, [_FORCE]),
    _mechanics("torque_diagram", "Torque About a Pivot", "Show where a force is applied and compute the signed two-dimensional moment about the pivot.",
               ["torque", "lever arm", "moment", "cross product"], "Forces and Work",
               {"lever_arm": _p("vector", [2, 0.5], min_value=-5, max_value=5), "force_scale": _SCALE}, [_FORCE]),
]

PHYSICS_MANIM_SYMBOLS = {
    f"physics.{key}": symbols for key, symbols in {
        "force_diagram": ("Arrow", "VGroup", "MathTex"), "quantity_arrow": ("Arrow", "MathTex"),
        "energy_bar_chart": ("BarChart", "Text"), "pendulum": ("always_redraw", "Line", "Dot"),
        "spring_mass_diagram": ("VMobject.set_points_as_corners", "Rectangle", "always_redraw"),
        "collision_diagram": ("Arrow", "VGroup", "MathTex"), "kinematics_time_plot": ("Axes.plot",),
        "projectile_measures": ("ParametricFunction", "DashedLine", "MathTex"),
        "centripetal_diagram": ("Circle", "Arrow", "MathTex"), "inclined_plane": ("Polygon", "Arrow", "MathTex"),
        "constant_force_work": ("Arrow", "MathTex"), "torque_diagram": ("Arrow", "MathTex"),
    }.items()
}

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
PHYSICS_FAMILY_PRESENTATION: dict[str, dict] = {
    "physics.force_diagram": {"parameters": {"scale": {"label": "Force scale", "help": "Scene units drawn per newton. Lower it for large forces.", "unit": "units/N"}}},
    "physics.potential_energy": {"parameters": {"height": {"help": "Height above the level where potential energy is zero.", "unit": "m", "group": "Physics"}}},
    "physics.pendulum": {"parameters": {"length": {"help": "Length of the pendulum.", "unit": "m", "group": "Physics"}}},
    "physics.kinematics_time_plot": {"parameters": {"duration": {"help": "Time span plotted, starting at t = 0."}}},
    "physics.projectile_measures": {"parameters": {
        "speed": {"label": "Launch speed", "help": "Speed of the projectile at launch."},
        "angle_degrees": {"label": "Launch angle", "help": "Angle above the horizontal at launch."}}},
    "physics.centripetal_diagram": {"parameters": {
        "radius": {"help": "Radius of the circular path.", "unit": "m", "group": "Physics"},
        "angle_degrees": {"label": "Position on circle", "help": "Where the object sits on the circle, anticlockwise from the right."}}},
    "physics.inclined_plane": {"parameters": {"angle_degrees": {"label": "Ramp angle", "help": "Angle of the ramp above the horizontal."}}},
}
