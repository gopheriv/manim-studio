"""What a new render may take over from an earlier one, and what must be drawn or mixed again."""
from __future__ import annotations

import math
import os
import shutil
import struct
import wave
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import api_support
from app.main import app
from app.render_cache import prune_cache
from app.render_identity import ArtifactManifest, RenderEnvironment, RenderIdentity, VideoVerification, content_hash, render_layers
from app.rendering import RenderSubmission, reuse
from app.rendering.models import unset_options
from app.rendering.runner import RenderExecutionRunner
from app.schemas import RenderRequest
from app.visual.contract import VisualReport

PROJECT = "5f0c6a52-0d6e-4a30-9a5a-6a8f3a1f6f10"


def identity(**changes) -> RenderIdentity:
    environment = RenderEnvironment(fingerprint="0" * 64, engineVersion="0.21.0", dependencies={"manim": "0.21.0"},
                                    resources={}, cacheable=changes.pop("cacheable", True), findings=[])
    return RenderIdentity(**{"irDigest": "2" * 64, "sourceHash": "3" * 64, "compilerVersion": "test",
                             "renderProfile": {"quality": "preview"}, "environment": environment, **changes})


def finished(video: Path, value: RenderIdentity) -> ArtifactManifest:
    now = datetime.now(UTC)
    return ArtifactManifest(
        projectId=PROJECT, identity=value, startedAt=now, completedAt=now, artifact=str(video), environmentStable=True,
        verification=VideoVerification(sha256=content_hash(video), sizeBytes=video.stat().st_size, codec="h264", width=320,
                                       height=180, frameRate="12/1", duration=1),
        visualReport=VisualReport.not_run("fixture", value.ir_digest))


def test_each_change_belongs_to_the_layer_it_affects():
    clip = {"id": "a", "label": "Voice", "assetId": "x", "start": 0.0, "volume": 1.0, "captionText": "Hello"}
    base = render_layers(identity(), [(clip, "1" * 64)])

    def layers(change=None, digest="1" * 64, **visual):
        return render_layers(identity(**visual), [({**clip, **(change or {})}, digest)])

    assert layers({"label": "Narration"}) == base  # The name of a clip is in neither the sound nor the picture.
    # A mux record of the soundtrack in the identity must not make the picture look different.
    assert layers(assetHashes={"audio:a": "9" * 64}) == base
    louder, words, other_file = layers({"volume": .5}), layers({"captionText": "Bye"}), layers(digest="2" * 64)
    assert louder.visual == words.visual == other_file.visual == base.visual
    assert words.audio == base.audio and len({base.audio, louder.audio, other_file.audio}) == 3
    assert len({value.composition for value in (base, louder, words, other_file)}) == 4
    for picture in ({"irDigest": "4" * 64}, {"renderProfile": {"quality": "production"}}, {"compilerVersion": "new"}):
        assert layers(**picture).visual != base.visual


def test_a_kept_video_is_used_once_verified_and_never_across_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path / "d"))
    source, labels, output = tmp_path / "source.mp4", tmp_path / "labels.json", tmp_path / "job" / "output.mp4"
    source.write_bytes(b"silent-video" * 50)
    labels.write_text('{"frames": []}')
    output.parent.mkdir()
    reuse.store_visual(finished(source, identity(assetHashes={"audio:a": "9" * 64})), "alice", source, labels)

    hit = reuse.load_visual(identity(), "alice", output)  # The same picture without that soundtrack.
    assert hit is not None and hit.verification.sha256 == content_hash(source)
    assert output.read_bytes() == source.read_bytes()
    assert output.with_name("native-labels.json").read_text() == '{"frames": []}'

    assert reuse.load_visual(identity(), "bob", output) is None
    assert reuse.load_visual(identity(), None, output) is None
    assert reuse.load_visual(identity(irDigest="5" * 64), "alice", output) is None
    assert reuse.load_visual(identity(cacheable=False), "alice", output) is None

    kept, = (tmp_path / "d" / "visuals" / "alice").glob("*/output-*.mp4")
    kept.write_bytes(kept.read_bytes()[:-1] + b"X")
    output.unlink()
    assert reuse.load_visual(identity(), "alice", output) is None and not output.exists()


def test_deleting_a_project_removes_its_kept_videos_only(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path / "d"))
    source = tmp_path / "source.mp4"
    source.write_bytes(b"silent-video")
    reuse.store_visual(finished(source, identity()), None, source, tmp_path / "none.json")
    other = finished(source, identity(irDigest="4" * 64)).model_copy(update={"project_id": "another"})
    reuse.store_visual(other, None, source, tmp_path / "none.json")
    reuse.forget_project(None, PROJECT)
    assert [path.parent.name for path in (tmp_path / "d" / "visuals").glob("*/manifest.json")] == [
        identity(irDigest="4" * 64).cache_key()]


def test_kept_videos_are_bounded_by_size_as_well_as_by_number(tmp_path):
    entries = []
    for index in range(5):
        entry = tmp_path / (f"{index}" * 64)
        entry.mkdir()
        (entry / "output.mp4").write_bytes(bytes(100))
        entries.append(entry)

        os.utime(entry, (index + 1, index + 1))
    prune_cache(tmp_path, entries[0], max_bytes=300)
    assert [entry.exists() for entry in entries] == [True, False, False, True, True]  # The oldest one is in use.


def test_only_drafts_reuse_single_animations():
    draft = {"renderProfile": {"quality": "preview"}}
    assert reuse.keeps_animations(draft, "cairo", sandboxed=False)
    for change in ({"renderProfile": {"quality": "production"}}, {"productionExport": True}, {"pipelineRunId": "run"},
                   {"renderBudgetSeconds": 240}, {"forceRerender": True}):
        assert not reuse.keeps_animations({**draft, **change}, "cairo", sandboxed=False)
    assert not reuse.keeps_animations(draft, "opengl", sandboxed=False)
    assert not reuse.keeps_animations(draft, "cairo", sandboxed=True)


def test_two_renders_of_one_scene_never_share_the_animation_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path))
    with reuse.kept_animations(identity(), None, ("p", "s")) as first:
        with reuse.kept_animations(identity(), None, ("p", "s")) as second, \
                reuse.kept_animations(identity(), None, ("p", "other")) as other:
            assert first is not None and second is None and other not in {None, first}
    with reuse.kept_animations(identity(), None, ("p", "s")) as again:
        assert again == first
    with reuse.kept_animations(identity(cacheable=False), None, ("p", "s")) as unknown:
        assert unknown is None


def test_a_new_option_at_its_default_keeps_retry_keys_valid():
    request = RenderRequest.model_validate({"graph": {"nodes": [], "edges": []}})
    assert unset_options(request) == {"approved_run_id", "force_rerender", "formulas", "render_range"}
    forced = request.model_copy(update={"force_rerender": True})
    assert RenderSubmission.from_request("k" * 16, request, None).request_hash != \
        RenderSubmission.from_request("k" * 16, forced, None).request_hash


def _tone(path: Path, seconds: float) -> None:
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(index / 6))) for index in range(int(16000 * seconds))))


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="FFmpeg is not installed")
def test_real_edits_draw_and_mix_only_what_changed(tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path / "d"))

    def node(name, component, **parameters):
        return {"id": name, "componentId": component, "parameters": parameters, "position": {"x": 0, "y": 0}}

    def wire(source, target):
        return {"id": f"{source}-{target}", "source": source, "target": target, "sourceHandle": "object", "targetHandle": "object"}

    graph = {"nodes": [node("circle", "geometry.circle"), node("title", "typography.text", text="Reuse"),
                       node("draw", "animation.create"), node("write", "animation.fade_in"), node("move", "animation.shift", x=1.0, y=0)],
             "edges": [wire("circle", "draw"), wire("title", "write"), wire("circle", "move")]}
    timeline = [{"id": f"event-{index}", "nodeId": name, "start": index * .5, "duration": .5}
                for index, name in enumerate(("draw", "write", "move"))]
    with TestClient(app) as client:
        project = client.post("/api/projects", json={"name": "Reuse", "graph": graph, "timeline": timeline,
                                                     "scene": {"frameRate": 15}}).json()
        _tone(tmp_path / "tone.wav", 1)
        asset = client.post(f"/api/projects/{project['id']}/assets",
                            files={"file": ("tone.wav", (tmp_path / "tone.wav").read_bytes(), "audio/wav")}).json()
        clip = {"id": "tone", "label": "Tone", "kind": "music", "assetId": asset["id"], "start": .1, "captionText": "One"}
        body = {name: project[name] for name in ("graph", "timeline", "scene")} | {
            "projectId": project["id"], "sceneId": "main", "audioTracks": [clip]}

        def render(**changes):
            job = client.post("/api/renders", json={**body, **changes}).json()
            api_support.render_manager.active[job["id"]].future.result(timeout=100)
            job = client.get(f"/api/renders/{job['id']}").json()
            assert job["status"] == "succeeded", client.get(job["logsUrl"]).text[-3000:]
            return job, client.get(job["artifactUrl"]).content, client.get(job["manifestUrl"]).json()

        first, video, manifest = render()
        assert first["reused"] is None and first["progress"]["percent"] == 100
        assert first["progress"]["completedAnimations"] == first["progress"]["totalAnimations"] == 3
        with patch.object(RenderExecutionRunner, "_draw", side_effect=AssertionError("Manim was started")):
            quieter, _, changed = render(audioTracks=[{**clip, "volume": .2}])
            assert quieter["reused"] == "visual" and changed["layers"]["visual"] == manifest["layers"]["visual"]
            assert changed["layers"]["audio"] != manifest["layers"]["audio"]
            worded, _, _ = render(audioTracks=[{**clip, "captionText": "Two"}])
            assert worded["reused"] == "visual" and "Two" in client.get(worded["subtitlesUrl"]).text
            again, same, _ = render()
            assert again["reused"] == "composition" and same == video
            assert "One" in client.get(again["subtitlesUrl"]).text

        edited = {**graph, "nodes": [*graph["nodes"][:-1], node("move", "animation.shift", x=2.0, y=0)]}
        draft, partly, _ = render(graph=edited, audioTracks=[])
        assert draft["reused"] is None and draft["progress"]["cacheReusedAnimations"] == 2
        labels = (api_support.render_manager.root / draft["id"] / "native-labels.json").read_bytes()
        forced, complete, _ = render(graph=edited, audioTracks=[], forceRerender=True)
        assert forced["progress"]["cacheReusedAnimations"] == 0
        assert partly == complete  # Reused animations leave no trace in the picture or in what was measured in it.
        assert labels == (api_support.render_manager.root / forced["id"] / "native-labels.json").read_bytes()
