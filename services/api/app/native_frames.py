"""Which frames of a scene a native ManimCE 0.21 render draws. Imported by the launcher in the render process.

Manim rounds the number of frames of every animation on its own, so a long scene slowly runs away from its timeline and
its narration. Here each animation ends on the frame that its place on the timeline asks for.

A render of a part of the scene must show exactly what the complete render shows at the same time. Everything before
the part is therefore still played, only not drawn: Manim moves an animation to its end in one step, which is exact
unless something in the scene adds a little on every frame (a traced path, a turning camera). Those animations are
played frame by frame. The same holds for a still picture, which draws nothing but its last frame."""
from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

if __package__:
    from .native_progress import accumulates
else:
    from native_progress import accumulates

SAME = 9  # Decimals of a coordinate that count when two animations are compared. Moving in one step leaves other noise.


class Frames:
    def __init__(self, first: int | None = None, last: int | None = None, tick: Callable[[], None] | None = None) -> None:
        self.first, self.last, self.tick = first, last, tick
        self.elapsed = 0.0  # Seconds of the scene before the current animation, and what that is in frames.
        self.before = 0
        self.total = self.low = self.high = 0  # Of the current animation: all frames, and those to draw.
        self.playing = self.stepped = self.still = False

    @property
    def partial(self) -> bool:
        return self.last is not None

    def plan(self, scene: Any, animations: list[Any]) -> None:
        """Called when the animations of a play are known and before Manim decides whether to draw them."""
        from manim import Wait, config

        self.still = False
        if len(animations) == 1 and isinstance(animations[0], Wait):
            played, scene.animations = scene.animations, animations
            self.still = not scene.should_update_mobjects()
            scene.animations = played
        self.seconds = max(animation.run_time for animation in animations)
        self.total = max(1, round((self.elapsed + self.seconds) * config.frame_rate) - self.before)
        self.stepped = not self.still and accumulates(scene, animations)
        self.low, self.high = 0, self.total
        if self.partial:
            self.low = min(self.total, max(0, self.first - self.before))
            self.high = max(self.low, min(self.total, self.last - self.before))
            if self.low >= self.high:
                self.low, self.high = 0, self.total
                scene.renderer.skip_animations = True

    def hidden(self, renderer: Any) -> bool:
        return self.playing and renderer.skip_animations

    def name(self, hash_play: str) -> str:
        """An animation that is drawn in part, or for one frame more or less, is another file."""
        whole = self.low == 0 and self.high == self.total
        return f"{hash_play}-{self.total}" if whole else f"{hash_play}-{self.total}-{self.low}-{self.high}"


def install(frames: Frames) -> None:
    import numpy as np
    from manim import config
    from manim.renderer import cairo_renderer
    from manim.renderer.cairo_renderer import CairoRenderer
    from manim.renderer.opengl_renderer import OpenGLRenderer
    from manim.scene.scene import Scene
    from manim.scene.scene_file_writer import SceneFileWriter
    from manim.utils import caching, hashing
    from manim.utils.exceptions import EndSceneEarlyException

    add_animated, progression = Scene.add_mobjects_from_animations, Scene.get_time_progression
    write_frame, hash_array = SceneFileWriter.write_frame, hashing._hash_ndarray

    def planned(scene: Any, animations: list[Any]) -> None:
        add_animated(scene, animations)
        if frames.playing:
            frames.plan(scene, animations)

    def moments(scene: Any, run_time: float, *args: Any, **kwargs: Any) -> Any:
        progress = progression(scene, run_time, *args, **kwargs)
        if frames.playing and (frames.stepped or not scene.renderer.skip_animations):
            times = np.minimum(np.arange(frames.total) / config.frame_rate, run_time)
            progress.iterable = times[0 if frames.stepped else frames.low:frames.high]
            progress.total = len(progress.iterable)
        return progress

    def freeze(renderer: Any, duration: float) -> None:
        renderer.add_frame(renderer.get_frame(), num_frames=frames.high - frames.low)

    def write_counted(writer: Any, frame: Any, num_frames: int = 1) -> None:
        # The OpenGL renderer hands over a pause as one frame that is written several times.
        repeated = frames.playing and frames.still and isinstance(frame, OpenGLRenderer)
        write_frame(writer, frame, num_frames=frames.high - frames.low if repeated else num_frames)

    def hash_rounded(array: Any) -> str:
        return hash_array(np.round(array, SAME) + 0.0 if array.dtype.kind == "f" else array)

    def named(hash_play: Callable[..., str]) -> Callable[..., str]:
        return lambda *args: frames.name(hash_play(*args)) if frames.playing else hash_play(*args)

    Scene.add_mobjects_from_animations, Scene.get_time_progression = planned, moments
    CairoRenderer.freeze_current_frame, SceneFileWriter.write_frame = freeze, write_counted
    hashing._hash_ndarray = hash_rounded
    hashing.KEYS_TO_FILTER_OUT.add("display_funcs")  # The camera gets it when it draws for the first time.
    for module in (cairo_renderer, caching):
        module.get_hash_from_play_call = named(module.get_hash_from_play_call)

    def drawn(render: Callable[..., None]) -> Callable[..., None]:
        @wraps(render)
        def with_choice(renderer: Any, scene: Any, time: float, *args: Any, **kwargs: Any) -> None:
            early = frames.playing and frames.stepped and round(time * config.frame_rate) < frames.low
            if early or frames.hidden(renderer):
                if frames.tick is not None:
                    frames.tick()
                return
            render(renderer, scene, time, *args, **kwargs)
        return with_choice

    def updated(update_frame: Callable[..., None]) -> Callable[..., None]:
        @wraps(update_frame)
        def with_choice(renderer: Any, *args: Any, **kwargs: Any) -> None:
            if not frames.hidden(renderer):
                update_frame(renderer, *args, **kwargs)
        return with_choice

    def framed(play: Callable[..., None]) -> Callable[..., None]:
        @wraps(play)
        def with_frames(renderer: Any, scene: Any, *args: Any, **kwargs: Any) -> None:
            if frames.partial and frames.before >= frames.last:
                raise EndSceneEarlyException()  # Manim's own way to finish a scene here.
            frames.playing = True
            try:
                play(renderer, scene, *args, **kwargs)
                if renderer.skip_animations and frames.stepped:
                    scene.update_mobjects(0)  # As after every animation that is drawn.
            finally:
                frames.playing = False
            frames.before += frames.total
            frames.elapsed += frames.seconds
        return with_frames

    for renderer in (CairoRenderer, OpenGLRenderer):
        renderer.render, renderer.update_frame = drawn(renderer.render), updated(renderer.update_frame)
        renderer.play = framed(renderer.play)
