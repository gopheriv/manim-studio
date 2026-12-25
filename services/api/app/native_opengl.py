"""Make Manim's OpenGL renderer draw a generated scene the way its Cairo renderer does. Runs in the render process.

The scenes are written once for both renderers, but ManimCE's OpenGL side ignores the background colour of a scene,
measures camera angles from another direction, uses another perspective, and has no plain VMobject, camera frame or
drawing order. Each difference is closed here, so generated code and saved projects stay as they are. Blocks whose
look cannot be reproduced are listed in rendering/preflight.py."""
from __future__ import annotations

from typing import Any

CAIRO_FOCAL_DISTANCE = 20.0  # The default of ThreeDCamera.
CAIRO_LIGHT = (-7.0, -9.0, 10.0)


def requested(arguments: list[str]) -> bool:
    return any(item == "--renderer=opengl" or (item == "--renderer" and following == "opengl")
               for item, following in zip(arguments, [*arguments[1:], ""], strict=True))


def install() -> None:
    import manim
    import numpy as np
    from manim import DEGREES, config
    from manim.animation.indication import Flash
    from manim.mobject.graphing.coordinate_systems import ThreeDAxes
    from manim.mobject.graphing.functions import ImplicitFunction
    from manim.mobject.opengl.opengl_mobject import OpenGLMobject
    from manim.mobject.opengl.opengl_vectorized_mobject import OpenGLVMobject
    from manim.renderer.opengl_renderer import OpenGLCamera, OpenGLRenderer
    from manim.renderer.shader import Shader
    from manim.scene.three_d_scene import ThreeDScene

    manim.VMobject = OpenGLVMobject  # `from manim import *` in the scene; Manim itself swaps the other classes.

    # Background and drawing order.
    update_frame, clear_screen = OpenGLRenderer.update_frame, OpenGLRenderer.clear_screen

    def use_background(renderer: Any, scene: Any) -> None:
        color = vars(scene.camera).get("background_color")
        if color is not None and color is not vars(renderer).get("studio_background"):
            renderer.background_color = renderer.studio_background = color

    def solid(mobject: Any) -> bool:
        return any(getattr(item, "shade_in_3d", False) for item in mobject.get_family())

    view: dict[str, Any] = {"direction": np.array([0.0, 0.0, 1.0])}

    def ordered_frame(self: Any, scene: Any) -> None:
        use_background(self, scene)
        view["direction"] = np.asarray(scene.camera.inverse_rotation_matrix)[2]  # Towards the viewer.
        mobjects = scene.mobjects
        ordered = sorted(mobjects, key=lambda item: getattr(item, "z_index", 0))
        if isinstance(scene, ThreeDScene):  # Cairo draws flat objects over the solid ones.
            ordered.sort(key=lambda item: not solid(item))
        scene.mobjects = ordered
        try:
            update_frame(self, scene)
        finally:
            scene.mobjects = mobjects

    def clear(self: Any) -> None:
        use_background(self, self.scene)
        clear_screen(self)

    def set_z_index(self: Any, z_index_value: float, family: bool = True) -> Any:
        for item in self.get_family() if family else [self]:
            item.z_index = z_index_value
        return self

    OpenGLRenderer.update_frame, OpenGLRenderer.clear_screen = ordered_frame, clear
    OpenGLMobject.set_z_index = set_z_index

    # Solids: hidden parts stay hidden, and faces are lit by the lamp of the Cairo camera.
    create, wrappers = OpenGLVMobject.__init__, OpenGLVMobject.get_shader_wrapper_list
    light = np.array(CAIRO_LIGHT)

    def create_solid(self: Any, *args: Any, shade_in_3d: bool = False, **kwargs: Any) -> None:
        create(self, *args, **kwargs)
        if shade_in_3d:
            self.shade_in_3d = self.depth_test = True

    def set_shade_in_3d(self: Any, value: bool = True, z_index_as_group: bool = False) -> Any:
        for item in self.get_family():
            item.shade_in_3d = value
        return self.apply_depth_test() if value else self.deactivate_depth_test()

    def brightness(points: Any) -> Any:
        """What Manim's get_shaded_rgb() adds to each face; `points` has the shape (faces, points, 3)."""
        normals = np.cross(points[:, 0] - points[:, -3], points[:, 3 % points.shape[1]] - points[:, 0])
        towards = light - points[:, ::3].mean(axis=1)
        lengths = np.linalg.norm(normals, axis=1) * np.linalg.norm(towards, axis=1)
        added = .5 * (np.einsum("ij,ij->i", normals, towards) / np.where(lengths > 0, lengths, 1)) ** 3
        return np.where(added < 0, added / 2, added)

    def lit_wrappers(self: Any) -> Any:
        members = self.family_members_with_points()
        groups: dict[int, list[Any]] = {}
        for item in members:
            if getattr(item, "shade_in_3d", False):
                groups.setdefault(len(item.points), []).append(item)
        if not groups:
            result = wrappers(self)
            for wrapper in result:
                wrapper.uniforms["studio_solid"] = 0.0
            return result
        kept, distance = [], {}
        for length, items in groups.items():
            points = np.stack([item.points for item in items])
            distance.update(zip(map(id, items), points.mean(axis=1) @ view["direction"], strict=True))
            if length < 6:
                continue
            for item, added in zip(items, brightness(points), strict=True):
                colors = {name: item.data[name] for name in ("fill_rgba", "stroke_rgba")}
                kept.append((item, colors))
                for name, value in colors.items():
                    lit = np.array(value, dtype=float)
                    lit[:, :3] = np.clip(lit[:, :3] + added, 0, 1)
                    item.data[name] = lit
        # Far faces first, so that see-through ones show what is behind them.
        ordered = sorted(members, key=lambda item: distance.get(id(item), np.inf))
        self.family_members_with_points = lambda: ordered
        try:
            result = wrappers(self)
        finally:
            del self.family_members_with_points
            for item, colors in kept:
                item.data.update(colors)
        for wrapper in result:
            wrapper.uniforms["studio_solid"] = float(wrapper.depth_test)
        return result

    OpenGLVMobject.__init__, OpenGLVMobject.set_shade_in_3d = create_solid, set_shade_in_3d
    OpenGLVMobject.get_shader_wrapper_list = lit_wrappers
    create_axes = ThreeDAxes.__init__

    def create_solid_axes(self: Any, *args: Any, **kwargs: Any) -> None:
        create_axes(self, *args, **kwargs)
        for axis in self.axes:  # Manim marks them only for Cairo, so they would shine through surfaces.
            axis.set_shade_in_3d(True)

    ThreeDAxes.__init__ = create_solid_axes

    # Edges. Manim fades a filled shape out over one and a half pixels outside its edge: small text looks bold, and the
    # faded border of a solid's face would hide the next face. Four samples per pixel make both unnecessary.
    set_uniform, make_buffer = Shader.set_uniform, OpenGLRenderer.get_frame_buffer_object
    read_buffer = OpenGLRenderer.get_raw_frame_buffer_object_data

    def set_edge(self: Any, name: str, value: Any) -> None:
        if name == "studio_solid":  # Lines on a solid lie on its faces; push the faces back a little.
            self.studio_solid = bool(value)
            self.context.polygon_offset = (1.0, 1.0) if value and "fill" in str(self.name) else (0.0, 0.0)
            return
        if name == "anti_alias_width" and "fill" in str(self.name):
            value = 1e-6 if getattr(self, "studio_solid", False) else value / 3
        set_uniform(self, name, value)

    def smooth_buffer(self: Any, context: Any, samples: int = 0) -> Any:
        self.studio_resolved = None
        if samples == 0 and context.max_samples >= 4:
            try:
                buffer = make_buffer(self, context, 4)
                self.studio_resolved = make_buffer(self, context, 0)
                return buffer
            except Exception:  # A driver without room for it: draw with single samples.
                self.studio_resolved = None
        return make_buffer(self, context, samples)

    def read_smooth(self: Any, dtype: str = "f1") -> bytes:
        resolved = getattr(self, "studio_resolved", None)
        if resolved is None:
            return read_buffer(self, dtype)
        drawn = self.frame_buffer_object
        self.context.copy_framebuffer(resolved, drawn)
        self.frame_buffer_object = resolved
        try:
            return read_buffer(self, dtype)
        finally:
            self.frame_buffer_object = drawn
            drawn.use()

    Shader.set_uniform, OpenGLRenderer.get_frame_buffer_object = set_edge, smooth_buffer
    OpenGLRenderer.get_raw_frame_buffer_object_data = read_smooth

    # Camera: the same angles, perspective, zoom and centre.
    set_orientation, move_camera = ThreeDScene.set_camera_orientation, ThreeDScene.move_camera
    begin_rotation = ThreeDScene.begin_ambient_camera_rotation

    def angles(options: dict[str, Any]) -> dict[str, Any]:
        if options.get("theta") is not None:
            options["theta"] = options["theta"] + 90 * DEGREES
        if options.get("gamma") is not None:
            options["gamma"] = -options["gamma"]
        return options

    def orient(self: Any, phi: Any = None, theta: Any = None, gamma: Any = None, zoom: float | None = None,
               focal_distance: float | None = None, frame_center: Any = None, **kwargs: Any) -> None:
        set_orientation(self, **angles({"phi": phi, "theta": theta, "gamma": gamma}), **kwargs)
        if focal_distance is not None:
            self.camera.studio_focal_distance = focal_distance
        if zoom is not None:
            self.camera.scale(config.frame_height / (zoom * self.camera.height))
        if frame_center is not None:
            self.camera.move_to(frame_center)

    def move(self: Any, phi: Any = None, theta: Any = None, gamma: Any = None, zoom: float | None = None,
             focal_distance: float | None = None, frame_center: Any = None, added_anims: Any = (), **kwargs: Any) -> None:
        if focal_distance is not None:  # Manim cannot animate it here; it changes at the start of the move.
            self.camera.studio_focal_distance = focal_distance
        move_camera(self, **angles({"phi": phi, "theta": theta, "gamma": gamma}), zoom=zoom, frame_center=frame_center,
                    added_anims=list(added_anims), **kwargs)

    def begin(self: Any, rate: float = 0.02, about: str = "theta") -> None:
        begin_rotation(self, rate=-rate if about.lower() == "gamma" else rate, about=about)

    ThreeDScene.set_camera_orientation, ThreeDScene.move_camera = orient, move
    ThreeDScene.begin_ambient_camera_rotation = begin
    OpenGLCamera.get_focal_distance = lambda self: getattr(self, "studio_focal_distance", CAIRO_FOCAL_DISTANCE)
    OpenGLCamera.frame = property(lambda self: self)  # MovingCameraScene moves self.camera.frame.

    copy_camera, interpolate = OpenGLCamera.copy, OpenGLCamera.interpolate

    def own_angles(self: Any, *args: Any, **kwargs: Any) -> Any:
        copied = copy_camera(self, *args, **kwargs)
        copied.euler_angles = np.array(self.euler_angles, dtype=float)
        return copied

    def turn(self: Any, start: Any, end: Any, alpha: float, *args: Any, **kwargs: Any) -> Any:
        self.euler_angles = (1 - alpha) * start.euler_angles + alpha * end.euler_angles
        return interpolate(self, start, end, alpha, *args, **kwargs)

    OpenGLCamera.copy, OpenGLCamera.interpolate = own_angles, turn

    # Manim writes the points of an outline into an array that may still hold the single curve of an animation's first
    # moment. That fails when frames are left out: in a render of a part of the scene, or a reused animation.
    blend = OpenGLMobject.interpolate

    def blend_resized(self: Any, start: Any, end: Any, *args: Any, **kwargs: Any) -> Any:
        if len(self.points) != len(start.points) == len(end.points):
            self.resize_points(len(start.points))
        return blend(self, start, end, *args, **kwargs)

    OpenGLMobject.interpolate = blend_resized

    flash = Flash.__init__
    Flash.__init__ = lambda self, point, *args, **kwargs: flash(
        self, point.get_center() if isinstance(point, OpenGLMobject) else point, *args, **kwargs)

    # A curve in several pieces: Manim's OpenGL paths reject a new piece that starts with a single point.
    generate = ImplicitFunction.generate_points

    def implicit_points(self: Any) -> Any:
        if not isinstance(self, OpenGLVMobject):
            return generate(self)
        pieces: list[Any] = []
        self.start_new_path = lambda point: pieces.append([point])
        self.add_points_as_corners = lambda points: pieces[-1].extend(points)
        smooth, self.use_smoothing = self.use_smoothing, False
        try:
            generate(self)
        finally:
            del self.start_new_path, self.add_points_as_corners
            self.use_smoothing = smooth
        curves = []
        for piece in pieces:
            corners = np.asarray(piece, dtype=float)
            if len(corners) > 1:
                curves.append(np.stack([corners[:-1], (corners[:-1] + corners[1:]) / 2, corners[1:]], axis=1).reshape(-1, 3))
        self.set_points(np.concatenate(curves) if curves else np.zeros((0, 3)))
        return self.make_smooth() or self if smooth and curves else self

    ImplicitFunction.generate_points = implicit_points
