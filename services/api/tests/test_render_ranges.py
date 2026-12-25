"""A render of a part of a scene shows exactly what the complete render shows during those seconds."""
from __future__ import annotations

import json
import math
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import api_support
from app.engine import renderer_capabilities
from app.main import app
from app.render_identity import renderer_environment
from app.rendering.finalizer import cut_clips
from app.rendering.preflight import chosen_range
from app.rendering.progress import scene_plan
from app.rendering.reuse import write_options
from app.schemas import AudioClip, RenderRequest

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg and ffprobe required")

# A traced path and a label that follows its object both depend on every frame before the wanted part.
SCENE = '''
from manim import *
config.frame_rate = 10
class GeneratedScene(Scene):
    def construct(self):
        dot, tracker = Dot(LEFT * 3), ValueTracker(0)
        dot.add_updater(lambda item: item.move_to([3 * np.cos(tracker.get_value()), 2 * np.sin(tracker.get_value()), 0]))
        square = Square()
        self.add(dot)
        self.play(FadeIn(square), run_time=.5)
        if TRACED:
            self.add(TracedPath(dot.get_center))
        self.play(tracker.animate.set_value(4), run_time=1)
        self.wait(.6)
        self.play(square.animate.shift(RIGHT).rotate(1), run_time=.5)
        self.play(FadeOut(square), run_time=.4)
'''

# Runs the launcher and writes a digest of every frame that reaches the encoder.
HASHED = '''
import hashlib, json, sys
sys.path.insert(0, sys.argv.pop(1))
out = sys.argv.pop(1)
import native_label_capture as launcher
from manim.scene.scene_file_writer import SceneFileWriter
seen, write = [], SceneFileWriter.write_frame
def hashing(writer, frame, num_frames=1):
    picture = frame if hasattr(frame, "tobytes") else frame.get_frame()  # The OpenGL renderer hands over itself.
    seen.extend([hashlib.sha1(picture.tobytes()).hexdigest()] * num_frames)
    write(writer, frame, num_frames=num_frames)
SceneFileWriter.write_frame = hashing
try:
    launcher.render()
finally:  # Manim's command line ends the process itself.
    json.dump(seen, open(out, "w"))
'''


def clip(**changes) -> AudioClip:
    return AudioClip(**{"id": "a", "label": "Voice", "assetId": "x", "start": 2.0, "duration": 4.0, "trimStart": 1.0,
                        "fadeIn": 1.0, "fadeOut": 1.0, "captionText": "Hello", **changes})


def test_the_sound_of_a_part_is_cut_and_moved():
    def cut(start, end, **changes):
        return [item for item, _ in cut_clips([(clip(**changes), Path("a.wav"))], start, end)]

    [inside] = cut(1, 10)  # The whole clip is heard, one second earlier.
    assert (inside.start, inside.trim_start, inside.duration, inside.fade_in, inside.fade_out) == (1, 1, 4, 1, 1)
    [middle] = cut(3.5, 4.5)  # Neither its beginning nor its end.
    assert (middle.start, middle.trim_start, middle.duration, middle.fade_in, middle.fade_out) == (0, 2.5, 1, 0, 0)
    assert middle.caption_text == "Hello"
    assert cut(0, 2) == [] and cut(6, 9) == []


def test_a_range_must_contain_something_to_render(monkeypatch):
    def part(start, end, **changes):
        return chosen_range(RenderRequest.model_validate({
            "graph": {"nodes": [], "edges": []}, "timeline": [{"nodeId": "a", "start": 0, "duration": 6}],
            "renderRange": {"start": start, "end": end}, **changes}))

    chosen = part(2, 100)
    assert (chosen.start, chosen.end) == (2, 6)  # It ends with the scene.
    assert part(0, 6) is None  # The whole scene is an ordinary render and may use its cache.
    for start, end in ((6, 8), (5.95, 7)):
        with pytest.raises(HTTPException) as refused:
            part(start, end)
        assert refused.value.status_code == 422 and refused.value.detail[0]["code"] == "render.range_empty"
    with pytest.raises(ValidationError):
        part(3, 3)
    with pytest.raises(ValidationError):  # What was approved is the whole lesson.
        part(1, 2, approvedRunId="5f0c6a52-0d6e-4a30-9a5a-6a8f3a1f6f10")


def test_progress_of_a_part_counts_its_own_frames():
    plan = scene_plan(SCENE, [], {"renderProfile": {"frameRate": 10, "frames": [12, 20]},
                                  "timeline": [{"start": 0, "duration": 3}]})
    assert (plan.frames, plan.skipped, plan.seconds, plan.animations) == (8, 12, .8, None)


def draw(folder: Path, code: str, frames: list[int] | None, partial: Path | None = None,
         backend: str = "cairo") -> list[str]:
    folder.mkdir()
    (folder / "scene.py").write_text(code, encoding="utf-8")
    (folder / "hashed.py").write_text(HASHED, encoding="utf-8")
    write_options(folder, partial, frames=frames)
    subprocess.run([sys.executable, str(folder / "hashed.py"), str(Path(__file__).parents[1] / "app"), str(folder / "h.json"),
                    str(folder / "encoding.started"), "", "render", "--resolution", "160,90", "--media_dir", str(folder),
                    "--progress_bar", "none", *(["--renderer=opengl", "--write_to_movie"] if backend == "opengl" else []),
                    *([] if partial else ["--disable_caching"]), str(folder / "scene.py"),
                    "GeneratedScene"], check=True, capture_output=True, timeout=100, env=renderer_environment())
    return json.loads((folder / "h.json").read_bytes())


@needs_ffmpeg
@pytest.mark.parametrize("traced", [False, True])
def test_every_frame_of_a_part_equals_the_same_frame_of_the_whole(tmp_path, traced):
    code = SCENE.replace("TRACED", str(traced))
    whole = draw(tmp_path / "w", code, None)
    assert len(whole) == 30
    # From inside the moving animation to inside the pause, and the end.
    for index, (first, last) in enumerate(((9, 18), (20, 30))):
        assert draw(tmp_path / str(index), code, [first, last]) == whole[first:last]


@needs_ffmpeg
def test_the_graphics_card_can_skip_writing_animations(tmp_path):
    if not renderer_capabilities()["opengl"]:
        pytest.skip("OpenGL required")
    code = '''
from manim import *
config.frame_rate = 10
class GeneratedScene(Scene):
    def construct(self):
        text = Text("Write me")
        self.play(Write(text), run_time=1)
        self.play(text.animate.shift(UP), run_time=1)
'''
    whole = draw(tmp_path / "w", code, None, backend="opengl")
    assert len(whole) == 20
    assert draw(tmp_path / "p", code, [12, 18], backend="opengl") == whole[12:18]


@needs_ffmpeg
def test_a_cut_animation_is_never_reused_as_the_whole_one(tmp_path):
    code, kept = SCENE.replace("TRACED", "False"), tmp_path / "k"
    kept.mkdir()
    part = draw(tmp_path / "a", code, [9, 18], kept)
    assert draw(tmp_path / "b", code, [9, 18], kept) == []  # The same part again comes from the kept files.
    whole = draw(tmp_path / "c", code, None, kept)
    assert len(whole) == 30 and whole[9:18] == part


@needs_ffmpeg
def test_a_part_is_rendered_with_its_sound_and_never_taken_for_the_scene(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path / "d"))
    graph = {"nodes": [{"id": "circle", "componentId": "geometry.circle"}, {"id": "draw", "componentId": "animation.create"},
                       {"id": "move", "componentId": "animation.shift", "parameters": {"x": 2, "y": 0}}],
             "edges": [{"id": name, "source": "circle", "target": name} for name in ("draw", "move")]}
    timeline = [{"nodeId": "draw", "start": 0, "duration": 1}, {"nodeId": "move", "start": 1, "duration": 1}]
    with wave.open(str(tmp_path / "t.wav"), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(index / 6))) for index in range(32000)))
    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "Part", "graph": graph, "timeline": timeline,
                                                     "scene": {"frameRate": 10}}).json()
        asset = client.post(f"/api/projects/{project['id']}/assets",
                            files={"file": ("t.wav", (tmp_path / "t.wav").read_bytes(), "audio/wav")}).json()
        body = {name: project[name] for name in ("graph", "timeline", "scene")} | {
            "projectId": project["id"], "sceneId": "main",
            "audioTracks": [{"id": "t", "label": "T", "assetId": asset["id"], "start": .5, "captionText": "Now"}]}

        def render(**changes):
            job = client.post("/api/renders", json={**body, **changes}).json()
            api_support.render_manager.active[job["id"]].future.result(timeout=100)
            job = client.get(f"/api/renders/{job['id']}").json()
            assert job["status"] == "succeeded", client.get(job["logsUrl"]).text[-3000:]
            return job, client.get(job["manifestUrl"]).json()

        part, manifest = render(renderRange={"start": .8, "end": 1.4})
        assert part["renderRange"] == {"start": .8, "end": 1.4} and part["hasAudio"]
        assert abs(manifest["verification"]["duration"] - .6) < .05
        assert manifest["identity"]["renderProfile"]["frames"] == [8, 14]
        assert "00:00:00.000 --> 00:00:00.600" in client.get(part["subtitlesUrl"]).text
        whole, _ = render()
        assert whole["renderRange"] is None and whole["reused"] is None  # Nothing of the part stands in for the scene.
        again, _ = render(renderRange={"start": .8, "end": 1.4})
        assert again["reused"] == "composition"
        listed = client.get(f"/api/projects/{project['id']}/renders").json()
        assert [job["renderRange"] is None for job in listed] == [False, True, False]
