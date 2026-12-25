"""Every failed render names the reason and, where there is one, the block that caused it."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.rendering.diagnostics import failure_issues, finished_notes, stopped_issues
from app.rendering.finalizer import AudioFinalizationError
from app.rendering.progress import Block, ProgressReader, RenderLimits, RenderStalled, RenderTimeLimit, ScenePlan
from app.schemas import AudioClip
from app.services.audio import AudioServiceError

APP = Path(__file__).resolve().parents[1] / "app"
SOURCE_MAP = [{"startLine": 6, "endLine": 6, "nodeId": "formula", "operation": "formula", "parameters": ["tex"]},
              {"startLine": 9, "endLine": 9, "nodeId": "reveal", "eventId": "event-1", "operation": "fade_in"}]


def folder(tmp_path: Path, failure: dict | None = None, log: str = "Command: manim --renderer cairo scene.py\n") -> tuple[Path, Path, Path]:
    media = tmp_path / "media-1"
    media.mkdir(exist_ok=True)
    (tmp_path / "source-map.json").write_text(json.dumps(SOURCE_MAP))
    (tmp_path / "render.log").write_text(log)
    if failure is not None:
        (media / "failure.json").write_text(json.dumps(
            {"message": "", "chain": [], "tex": None, "frames": [{"line": 6, "function": "construct"}], **failure}))
    return tmp_path, media, tmp_path / "render.log"


def tex(**fields) -> dict:
    return {"expression": r"\special{dvisvgm:raw <g id='unique000'>}\frac{1}{x\special{dvisvgm:raw </g>}", "error": None,
            "missing": False, **fields}


@pytest.mark.parametrize("failure, code, text", [
    ({"type": "FileNotFoundError", "tex": tex(missing=True)}, "render.tex_missing", r"not installed here: \frac{1}{x"),
    ({"type": "ValueError", "tex": tex(error="Missing } inserted. x")}, "render.tex_syntax", "LaTeX says: Missing } inserted. x"),
    ({"type": "ZeroDivisionError", "message": "division by zero"}, "render.expression", "division by zero"),
    ({"type": "ValueError", "message": "math domain error"}, "render.expression", "math domain error"),
    ({"type": "MemoryError", "chain": ["MemoryError: Unable to allocate 9 GiB"]}, "render.memory", "out of memory"),
    ({"type": "AttributeError", "message": "no"}, "render.runtime", "Manim reported AttributeError at generated line 6."),
])
def test_a_failure_becomes_an_issue_on_its_block(tmp_path, failure, code, text):
    [issue] = failure_issues(*folder(tmp_path, failure), 1)
    assert (issue.code, issue.node_id, issue.source_line) == (code, "formula", 6)
    assert text in issue.message and issue.resolution


def test_graphics_card_failures_are_only_reported_for_that_renderer(tmp_path):
    failure = {"type": "Error", "message": "cannot create context", "chain": ["Error: moderngl cannot create context"], "frames": []}
    [issue] = failure_issues(*folder(tmp_path, failure, "Command: manim --renderer opengl scene.py\n"), 1)
    assert issue.code == "render.opengl" and "Cairo" in issue.resolution and issue.node_id is None
    [issue] = failure_issues(*folder(tmp_path, failure), 1)
    assert issue.code == "render.process"


def test_an_unexplained_exit_is_still_described(tmp_path):
    [issue] = failure_issues(*folder(tmp_path), 3221225477)
    assert issue.code == "render.process" and "3221225477" in issue.message
    [issue] = failure_issues(*folder(tmp_path), 137)
    assert issue.code == "render.memory"


def test_a_stopped_render_names_the_block_that_was_playing(tmp_path):
    job_dir, media, log = folder(tmp_path)
    (media / "progress.json").write_text(json.dumps({"completed": 20, "frames": 5, "drawn": 5, "line": 8}))
    plan = ScenePlan(animations=31, frames=100, three_d=True, blocks={8: Block("Fade In · Text", "reveal", "event-1")})
    reader = ProgressReader(plan, media, log, RenderLimits(90, 180, 240, 900))
    reader.poll()
    for error, code in ((RenderStalled("stalled " + reader.position()), "render.stalled"), (RenderTimeLimit("limit"), "render.time_limit")):
        [issue] = stopped_issues(error, job_dir, reader)
        assert (issue.code, issue.node_id, issue.event_id) == (code, "reveal", "event-1") and "OpenGL" in issue.resolution
    assert "animation 21 of 31 (Fade In · Text)" in reader.position()
    # A grouped play() call reports its first line, which is not in the source map.
    folder(tmp_path, {"type": "TypeError", "frames": [{"line": 8, "function": "construct"}]})
    [issue] = failure_issues(job_dir, media, log, 1, reader)
    assert (issue.code, issue.node_id) == ("render.runtime", "reveal")


def test_a_failure_outside_the_scene_blames_no_block(tmp_path):
    # Manim's own code failed before the scene ran: naming a block would send the author to the wrong place.
    failure = {"type": "OSError", "message": "no display", "frames": [{"line": 900, "function": "run"}]}
    [issue] = failure_issues(*folder(tmp_path, failure), 1)
    assert (issue.code, issue.node_id) == ("render.process", None) and "no display" in issue.message


def test_the_innermost_scene_line_decides_which_block_is_named(tmp_path):
    failure = {"type": "AttributeError", "message": "no",
               "frames": [{"line": 6, "function": "construct"}, {"line": 900, "function": "get_center"}]}
    [issue] = failure_issues(*folder(tmp_path, failure), 1)
    assert (issue.node_id, issue.source_line) == ("formula", 6)


def test_running_out_of_time_before_the_first_animation_blames_no_block(tmp_path):
    job, media, log = folder(tmp_path)
    reader = ProgressReader(ScenePlan(animations=3, frames=100), media, log, RenderLimits(None, None, 240, 240))
    [issue] = stopped_issues(RenderTimeLimit("The render reached its limit of 240 seconds before the first animation."), job, reader)
    assert (issue.code, issue.node_id) == ("render.time_limit", None) and "before the first animation" in issue.message


def test_a_sound_problem_names_the_clip(tmp_path):
    clip = AudioClip.model_validate({"id": "c1", "label": "Intro voice", "kind": "voiceover", "assetId": "a", "start": 0})
    [issue] = stopped_issues(AudioFinalizationError("FFmpeg failed.", clip), tmp_path, None)
    assert (issue.code, issue.target_id) == ("render.audio", "c1") and '"Intro voice"' in issue.message
    [issue] = stopped_issues(AudioServiceError("FFmpeg audio muxing timed out."), tmp_path, None)
    assert issue.code == "render.audio" and issue.target_id is None
    assert stopped_issues(ValueError("other"), tmp_path, None) == []


def test_the_real_launcher_records_the_line_and_objects_that_vanish(tmp_path):
    scene = ("from manim import *\nimport numpy as np\n\nclass GeneratedScene(Scene):\n    def construct(self):\n"
             "        obj_gone = Dot(np.array([float('nan'), 0.0, 0.0]))\n"
             "        obj_formula = Circle()\n        self.play(\n            FadeIn(VGroup(obj_gone, obj_formula)), run_time=0.1)\n"
             "        obj_formula.add_updater(lambda item, dt: item.scale(1 / 0))\n        self.wait(0.2)\n")
    job_dir, media, log = folder(tmp_path)
    (tmp_path / "scene.py").write_text(scene)
    result = subprocess.run([sys.executable, str(APP / "native_label_capture.py"), str(media / "encoding.started"), "", "-ql", "--silent",
                             "--format", "mp4", "--media_dir", str(media), "--disable_caching", str(tmp_path / "scene.py"), "GeneratedScene"],
                            capture_output=True, timeout=100, check=False)
    failure = json.loads((media / "failure.json").read_bytes())
    assert result.returncode == 1 and failure["type"] == "ZeroDivisionError"
    assert failure["frames"][-1] == {"line": 10, "function": "<lambda>"}
    [note] = finished_notes(job_dir, media)
    assert (note.code, note.node_id) == ("render.not_finite", "formula")  # Line 6 belongs to that block in the source map.
