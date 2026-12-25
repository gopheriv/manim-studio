"""Why a native ManimCE render failed, recorded inside the render process where the exception still has its frames.

Manim prints a boxed, wrapped traceback that is hard to read back. The launcher writes failure.json instead: the
exception, the lines of the generated scene it passed through, and the formula that was being typeset. It also notes
objects whose points stopped being finite: Manim draws nothing for them and reports no error."""
from __future__ import annotations

import re
import sys
import traceback
from pathlib import Path

if __package__:
    from .native_progress import replace_json
else:
    from native_progress import replace_json

FAILURE_FILE = "failure.json"
NOTES_FILE = "render-notes.json"
MAX_TEXT = 600


def _tex_error(folder: Path, known: set[str]) -> str | None:
    """The "! ..." line of the TeX log that this run wrote, with the line that shows where it is."""
    try:
        logs = sorted((path for path in folder.glob("*.log") if path.name not in known), key=lambda path: path.stat().st_mtime)
        lines = logs[-1].read_text(encoding="utf-8", errors="replace").splitlines() if logs else []
    except OSError:
        return None
    for index, line in enumerate(lines):
        if line.startswith("!"):
            place = next((item for item in lines[index + 1:index + 12] if re.match(r"l\.\d+", item)), "")
            return " ".join(f"{line[1:].strip()} {re.sub(r'^l[.][0-9]+', '', place).strip()}".split())[:MAX_TEXT]
    return None


class Failure:
    def __init__(self, folder: Path, source: Path | None) -> None:
        self.folder, self.source = folder, source
        self.expression: str | None = None
        self.tex_error: str | None = None
        self.written = False
        self.broken: dict[str, int] = {}

    def frames(self, error: BaseException) -> list[dict]:
        """Lines of the generated scene, outermost first."""
        if self.source is None:
            return []
        return [{"line": frame.lineno, "function": frame.name} for frame in traceback.extract_tb(error.__traceback__)
                if frame.lineno and Path(frame.filename).name == self.source.name
                and Path(frame.filename).resolve() == self.source]

    def record(self, error: BaseException) -> None:
        if self.written:
            return
        chain, cause = [], error
        while cause is not None and len(chain) < 5:
            chain.append(f"{type(cause).__name__}: {cause}"[:MAX_TEXT])
            cause = cause.__cause__ or (None if cause.__suppress_context__ else cause.__context__)
        self.written = replace_json(self.folder / FAILURE_FILE, {
            "type": type(error).__name__, "message": str(error)[:MAX_TEXT], "chain": chain, "frames": self.frames(error),
            "tex": None if self.expression is None else {
                "expression": self.expression[:MAX_TEXT], "error": self.tex_error,
                "missing": isinstance(error, FileNotFoundError)}})

    def check_points(self, scene) -> None:
        """Remember the objects of construct() with points that are not numbers, and the animation it happened in."""
        import numpy as np
        shown = [item for item in scene.get_mobject_family_members() if len(item.points)]
        broken = {id(item) for item in shown if not np.isfinite(item.points).all()}
        if not broken:
            return
        code, frame = scene.construct.__func__.__code__, sys._getframe()
        while frame is not None and frame.f_code is not code:
            frame = frame.f_back
        for name, value in (frame.f_locals.items() if frame is not None else ()):
            family = getattr(value, "get_family", None)
            if name.startswith("obj_") and callable(family) and broken.intersection(map(id, family())):
                self.broken.setdefault(name, scene.renderer.num_plays)

    def save_notes(self) -> None:
        if self.broken:
            replace_json(self.folder / NOTES_FILE, {"notFinite": self.broken})


def install(folder: Path, arguments: list[str]) -> Failure:
    from manim import config
    from manim.mobject.text import tex_mobject
    from manim.scene.scene import Scene

    source = next((Path(item).resolve() for item in reversed(arguments) if item.endswith(".py")), None)
    failure = Failure(folder, source)
    start, render, typeset = Scene.__init__, Scene.render, tex_mobject.tex_to_svg_file

    def recorded(call):
        def run(*args, **kwargs):
            try:
                return call(*args, **kwargs)
            except Exception as error:
                try:
                    failure.record(error)
                except Exception as problem:  # Reporting must never replace the error itself.
                    print(f"The failure could not be described ({type(problem).__name__}).", file=sys.stderr)
                raise
        return run

    def typeset_recorded(expression, *args, **kwargs):
        tex_folder = config.get_dir("tex_dir")
        known = {path.name for path in tex_folder.glob("*.log")} if tex_folder.is_dir() else set()
        try:
            return typeset(expression, *args, **kwargs)
        except Exception:
            failure.expression = str(expression)
            failure.tex_error = _tex_error(tex_folder, known)
            raise

    Scene.__init__ = recorded(start)  # Creating the scene also creates the OpenGL context.
    Scene.render = recorded(render)
    tex_mobject.tex_to_svg_file = typeset_recorded
    return failure
