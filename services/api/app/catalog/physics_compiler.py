from __future__ import annotations

from typing import Any

from .compiler import ObjectEmitter, _color, _input_id, _num, _var, _vector


PHYSICS_PREAMBLE = r'''
def _physics_vector(origin, vector, color):
    if np.linalg.norm(vector) < 1e-8:
        return Dot(origin, radius=0.07, color=color)
    return Arrow(origin, origin + vector, buff=0, color=color)

def _physics_quantity(origin, vector, scale, color, symbol, units):
    arrow = _physics_vector(origin, vector * scale, color)
    magnitude = float(np.linalg.norm(vector))
    label = MathTex(rf"{symbol} = {magnitude:.3g}\ {units}", font_size=30, color=color)
    return VGroup(arrow, label.next_to(arrow, UP, buff=0.2))

def _physics_free_body(origin, scale, forces):
    body = RoundedRectangle(width=0.8, height=0.62, corner_radius=0.1,
                            stroke_color=WHITE, fill_color=GREY_E, fill_opacity=0.9).move_to(origin)
    items = [body]
    colors = (BLUE, GOLD, TEAL, RED, PURPLE, GREEN)
    for i, force in enumerate(forces):
        color = colors[i % len(colors)]
        glyph = _physics_vector(origin, scale * force, color)
        tip = origin + scale * force
        label = MathTex(rf"F_{{{i + 1}}} = {np.linalg.norm(force):.3g}\ \mathrm{{N}}", font_size=24, color=color)
        label.move_to(tip + (0.26 + 0.22 * (i % 3)) * UP + 0.18 * (-1)**i * RIGHT)
        items.extend((glyph, label))
    return VGroup(*items)

def _physics_energy(kinetic, potential):
    values = [kinetic, potential, kinetic + potential]
    upper = max(1.0, max(values) * 1.15)
    chart = BarChart(values, bar_names=["Kinetic", "Potential", "Total"], bar_colors=[BLUE, TEAL, GOLD],
                     y_range=[0, upper, upper / 4], x_length=7, y_length=3.6,
                     y_axis_config={"decimal_number_config": {"num_decimal_places": 1}})
    labels = chart.get_bar_labels(font_size=25)
    heading = Text("Mechanical energy (J)", font_size=27).next_to(chart, UP)
    return VGroup(chart, labels, heading).move_to(ORIGIN)

def _physics_pendulum(time, length, amplitude, gravity, color):
    pivot = np.array([0.0, 2.1, 0.0])
    theta = amplitude * np.cos(np.sqrt(gravity / length) * time)
    bob = pivot + length * np.array([np.sin(theta), -np.cos(theta), 0.0])
    guide = Arc(radius=length, start_angle=-PI / 2 - amplitude, angle=2 * amplitude,
                arc_center=pivot, color=GREY, stroke_width=2)
    return VGroup(guide, DashedLine(pivot, pivot + length * DOWN, color=GREY),
                  Line(pivot, bob, color=WHITE), Dot(pivot, radius=0.06), Dot(bob, radius=0.2, color=color))

def _physics_spring(displacement, rest_length, coils, color):
    anchor = 3.4 * LEFT
    x = float(np.clip(rest_length + displacement, 0.5, 6.6))
    end = anchor + x * RIGHT
    points = [anchor, anchor + 0.16 * RIGHT]
    points.extend(anchor + (0.16 + (x - 0.32) * (k + 1) / (coils * 2 + 1)) * RIGHT
                  + (0.18 if k % 2 == 0 else -0.18) * UP for k in range(coils * 2))
    points.extend((end - 0.16 * RIGHT, end))
    spring = VMobject(stroke_color=color, stroke_width=4).set_points_as_corners(points)
    body = Rectangle(width=0.7, height=0.56, color=color, fill_opacity=0.4).move_to(end + 0.35 * RIGHT)
    wall = Line(anchor + 0.6 * DOWN, anchor + 0.6 * UP, color=WHITE)
    rest = DashedLine(anchor + rest_length * RIGHT + 0.65 * DOWN,
                      anchor + rest_length * RIGHT + 0.65 * UP, color=GREY)
    return VGroup(rest, wall, spring, body)

def _physics_collision(ma, mb, ua, ub, scale):
    va = ((ma - mb) * ua + 2 * mb * ub) / (ma + mb)
    vb = ((mb - ma) * ub + 2 * ma * ua) / (ma + mb)
    scale = min(scale, 1.85 / max(abs(ua), abs(ub), abs(va), abs(vb), 0.01))
    rows = []
    for y, title, speeds in ((1.2, "Before", (ua, ub)), (-1.2, "After", (va, vb))):
        rows.append(Text(title, font_size=24).move_to(np.array([-5, y, 0])))
        for i, speed in enumerate(speeds):
            pos = np.array([-2.25 if i == 0 else 2.25, y, 0.0])
            color = BLUE if i == 0 else GOLD
            glyph = _physics_vector(pos, speed * scale * RIGHT, color)
            rows.extend((Dot(pos, radius=0.14, color=color), glyph,
                         MathTex(rf"v_{{{'A' if i == 0 else 'B'}}}={speed:.3g}\ \mathrm{{m/s}}",
                                 font_size=24, color=color).next_to(glyph, UP, buff=0.12)))
    return VGroup(*rows)

def _physics_projectile(speed, angle, gravity, color):
    vx, vy = speed * np.cos(angle), speed * np.sin(angle)
    duration = 2 * vy / gravity
    distance, height = vx * duration, vy**2 / (2 * gravity)
    scale = min(9.0 / distance, 3.9 / height)
    origin = -0.5 * distance * scale * RIGHT + 2 * DOWN
    def position(t):
        return origin + scale * (vx * t * RIGHT + (vy * t - gravity * t**2 / 2) * UP)
    apex = position(duration / 2)
    foot = origin + distance / 2 * scale * RIGHT
    ground = Line(origin, position(duration), color=GREY)
    return VGroup(ground, ParametricFunction(position, t_range=(0, duration, duration / 100), color=color),
                  DashedLine(foot, apex, color=GOLD), Dot(apex, color=GOLD),
                  MathTex(rf"H={height:.3g}\ \mathrm{{m}}", color=GOLD, font_size=26).next_to(apex, UP),
                  MathTex(rf"R={distance:.3g}\ \mathrm{{m}}", font_size=26).next_to(ground, DOWN))

def _physics_circular(radius, speed, angle, scale):
    radial = np.array([np.cos(angle), np.sin(angle), 0.0])
    tangent = np.array([-radial[1], radial[0], 0.0])
    position = radius * radial
    acceleration = speed**2 / radius
    scale = min(scale, 2 / max(speed, acceleration))
    velocity_arrow = _physics_vector(position, speed * scale * tangent, BLUE)
    acceleration_arrow = _physics_vector(position, -acceleration * scale * radial, GOLD)
    return VGroup(Circle(radius=radius, color=GREY), Dot(position), velocity_arrow, acceleration_arrow,
                  MathTex(rf"v={speed:.3g}\ \mathrm{{m/s}}", font_size=25, color=BLUE).next_to(velocity_arrow, UP),
                  MathTex(rf"a_c={acceleration:.3g}\ \mathrm{{m/s^2}}", font_size=25, color=GOLD).next_to(acceleration_arrow, DOWN))

def _physics_incline(mass, angle, gravity):
    along = np.array([np.cos(angle), np.sin(angle), 0.0])
    outward = np.array([-along[1], along[0], 0.0])
    start = np.array([-2.8, -2.1, 0.0])
    high = start + 5.0 * along
    ramp = Polygon(start, np.array([high[0], start[1], 0.0]), high, color=GREY, fill_opacity=0.18)
    center = start + 2.8 * along + 0.32 * outward
    body = Rectangle(width=0.86, height=0.56, color=WHITE, fill_opacity=0.25).rotate(angle).move_to(center)
    weight = mass * gravity
    parallel = weight * np.sin(angle)
    perpendicular = weight * np.cos(angle)
    scale = 2.1 / weight
    downslope = _physics_vector(center, -parallel * scale * along, GOLD)
    normal = _physics_vector(center, -perpendicular * scale * outward, BLUE)
    return VGroup(ramp, body, _physics_vector(center, weight * scale * DOWN, WHITE), downslope, normal,
                  MathTex(rf"mg\sin\theta={parallel:.3g}\ \mathrm{{N}}", color=GOLD, font_size=22).next_to(downslope, LEFT),
                  MathTex(rf"mg\cos\theta={perpendicular:.3g}\ \mathrm{{N}}", color=BLUE, font_size=22).next_to(normal, RIGHT))

def _physics_work(force, displacement, scale):
    f = _physics_vector(ORIGIN, force * scale, BLUE)
    d = _physics_vector(ORIGIN, displacement, GOLD)
    work = float(np.dot(force, displacement))
    caption = MathTex(rf"W=\mathbf{{F}}\cdot\Delta\mathbf{{x}}={work:.3g}\ \mathrm{{J}}", font_size=35).to_edge(DOWN)
    return VGroup(f, d, MathTex("F", color=BLUE).next_to(f, LEFT), MathTex(r"\Delta x", color=GOLD).next_to(d, RIGHT), caption)

def _physics_torque(force, arm, scale):
    moment = float(arm[0] * force[1] - arm[1] * force[0])
    lever = _physics_vector(ORIGIN, arm, BLUE)
    arrow = _physics_vector(arm, force * scale, GOLD)
    caption = MathTex(rf"\tau_z={moment:.3g}\ \mathrm{{N\,m}}", font_size=35).to_edge(DOWN)
    return VGroup(Dot(ORIGIN), lever, arrow, MathTex("r", color=BLUE).next_to(lever, UP),
                  MathTex("F", color=GOLD).next_to(arrow, RIGHT), caption)
'''.strip()


def _v(i: dict[str, Any], key: str) -> str:
    return _var(_input_id(i, key))


def _forces(i: dict[str, Any]) -> str:
    values = i["forces"] if isinstance(i["forces"], list) else [i["forces"]]
    return f"[{', '.join(_var(value) for value in values)}]"


def _quantity(p: dict[str, Any], i: dict[str, Any]) -> str:
    unit_labels = {"force": ("F", r"\mathrm{N}"), "velocity": ("v", r"\mathrm{m/s}"),
                   "acceleration": ("a", r"\mathrm{m/s^2}"), "momentum": ("p", r"\mathrm{kg\,m/s}"),
                   "impulse": ("J", r"\mathrm{N\,s}")}
    key = next(key for key in unit_labels if key in i)
    symbol, units = unit_labels[key]
    return f"_physics_quantity({_vector(p['origin'])}, {_v(i, key)}, {_num(p['scale'])}, {_color(p['color'])}, {symbol!r}, {units!r})"


def _time_plot(p: dict[str, Any], i: dict[str, Any]) -> str:
    index = 0 if p["component"] == "x" else 1
    defaults = {"position": (0, 0), "velocity": (1.2, 1.0), "acceleration": (-0.2, -0.35)}
    position, velocity, acceleration = (
        f"{_v(i, key)}[{index}]" if key in i else _num(defaults[key][index])
        for key in ("position", "velocity", "acceleration")
    )
    expression = {"position": f"{position} + {velocity} * t + 0.5 * {acceleration} * t**2",
                  "velocity": f"{velocity} + {acceleration} * t", "acceleration": acceleration}[p["quantity"]]
    return f"{_v(i, 'axes')}.plot(lambda t: {expression}, x_range=[0, {_num(p['duration'])}], color={_color(p['color'])})"


PHYSICS_OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    "mechanics_net_force": lambda _p, i: f"np.sum({_forces(i)}, axis=0)",
    "mechanics_force_diagram": lambda p, i: f"_physics_free_body({_vector(p['origin'])}, {_num(p['scale'])}, {_forces(i)})",
    "mechanics_quantity_arrow": _quantity,
    "mechanics_momentum": lambda _p, i: f"{_v(i, 'mass')} * {_v(i, 'velocity')}",
    "mechanics_impulse": lambda p, i: f"{_num(p['seconds'])} * {_v(i, 'force')}",
    "mechanics_impulse_to_velocity": lambda _p, i: f"{_v(i, 'velocity')} + {_v(i, 'impulse')} / {_v(i, 'mass')}",
    "mechanics_kinetic_energy": lambda _p, i: f"0.5 * {_v(i, 'mass')} * np.dot({_v(i, 'velocity')}, {_v(i, 'velocity')})",
    "mechanics_potential_energy": lambda p, i: f"{_v(i, 'mass')} * {_num(p['gravity'])} * {_num(p['height'])}",
    "mechanics_energy_bar_chart": lambda _p, i: f"_physics_energy({_v(i, 'kinetic')}, {_v(i, 'potential')})",
    "mechanics_pendulum": lambda p, i: f"always_redraw(lambda: _physics_pendulum({_v(i, 'time')}.get_value(), {_num(p['length'])}, {_num(p['amplitude_degrees'])} * DEGREES, {_num(p['gravity'])}, {_color(p['color'])}))",
    "mechanics_spring_mass_diagram": lambda p, i: f"always_redraw(lambda: _physics_spring({_v(i, 'displacement')}.get_value(), {_num(p['rest_length'])}, {int(p['coils'])}, {_color(p['color'])}))",
    "mechanics_collision_diagram": lambda p, i: f"_physics_collision({_v(i, 'mass_a')}, {_v(i, 'mass_b')}, {_v(i, 'velocity_a')}[0], {_v(i, 'velocity_b')}[0], {_num(p['velocity_scale'])})",
    "mechanics_kinematics_time_plot": _time_plot,
    "mechanics_projectile_measures": lambda p, _i: f"_physics_projectile({_num(p['speed'])}, {_num(p['angle_degrees'])} * DEGREES, {_num(p['gravity'])}, {_color(p['color'])})",
    "mechanics_centripetal_diagram": lambda p, _i: f"_physics_circular({_num(p['radius'])}, {_num(p['speed'])}, {_num(p['angle_degrees'])} * DEGREES, {_num(p['scale'])})",
    "mechanics_inclined_plane": lambda p, i: f"_physics_incline({_v(i, 'mass')}, {_num(p['angle_degrees'])} * DEGREES, {_num(p['gravity'])})",
    "mechanics_constant_force_work": lambda p, i: f"_physics_work({_v(i, 'force')}, {_vector(p['displacement'])}, {_num(p['force_scale'])})",
    "mechanics_torque_diagram": lambda p, i: f"_physics_torque({_v(i, 'force')}, {_vector(p['lever_arm'])}, {_num(p['force_scale'])})",
}
