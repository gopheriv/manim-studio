"""Safe, unchanged generated prefixes; real before/after full-frame comparison, not just output timings."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from app.compiler import compile_graph
from app.render_identity import RenderEnvironment, RenderIdentity
from app.rendering import RenderManager
from app.rendering.preview_sections import Clip, PreviewSections, _play_ends
from app.schemas import ProjectDocument
from app.section_preview_capture import verified_loader

ROOT = Path(__file__).resolve().parents[3]


def compile_example(name, tail_duration=1.0):
    doc = ProjectDocument.model_validate_json((ROOT / "examples" / f"{name}.json").read_bytes())
    timeline = [*doc.timeline[:-1], doc.timeline[-1].model_copy(update={"duration": tail_duration})]
    result = compile_graph(doc.graph, timeline, doc.scene.model_copy(update={"pixel_width": 320, "pixel_height": 180, "frame_rate": 12}))
    assert result.valid and result.code and result.render_profile
    return result


def ident(compiled):
    return RenderIdentity(irDigest=compiled.ir_digest, compilerVersion="compiler-A", sourceHash=hashlib.sha256(compiled.code.encode()).hexdigest(),
                          renderProfile=compiled.render_profile.model_dump(by_alias=True), environment=RenderEnvironment(
                              cacheable=True, fingerprint="fingerprint-A", engineVersion="0.21.0", dependencies={"renderer": "cairo"},
                              resources={"backend": "compiler-A"}, findings=[]))


def test_scope_full_setup_and_prefix(monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_PREVIEW_SECTIONS", "1")
    monkeypatch.setattr("app.rendering.preview_sections.section_config_clear", lambda: True)
    a, b = [compile_example("geometry_circle", d) for d in (1.0, 1.5)]
    cache = PreviewSections()

    def keys(c, owner=None, scope=("project", "scene"), identity=None):
        p = cache.plan(c.code, identity or ident(c), owner, scope)
        assert p is not None
        return p.keys

    ka, kb = keys(a), keys(b)
    assert len(ka) == 2 and ka[0] == kb[0] and ka[1] != kb[1]
    assert set(ka).isdisjoint(keys(a, owner="other"))
    assert set(ka).isdisjoint(keys(a, scope=("project", "other")))
    assert set(ka).isdisjoint(keys(a, scope=("other", "scene")))
    ii = ident(a)
    for diff in ({"compiler_version": "compiler-B"}, {"asset_hashes": {"changed": "bytes"}}, {"render_profile": {**ii.render_profile, "frameRate": 30}},
                 {"environment": ii.environment.model_copy(update={"fingerprint": "different"})}):
        assert set(ka).isdisjoint(keys(a, identity=ii.model_copy(update=diff)))
    assert not cache.plan(a.code, ii.model_copy(update={"ir_digest": None}), None, ("project", "scene"))
    assert not cache.plan(a.code, ii.model_copy(update={"source_hash": "wrong"}), None, ("project", "scene"))
    assert not cache.plan(a.code, ii, None, None)
    assert not cache.plan(a.code, ii.model_copy(update={"environment": ii.environment.model_copy(update={"cacheable": False})}), None, ("p", "s"))
    assert not _play_ends(a.code.replace("Circle(", "always_redraw("))
    assert not _play_ends(a.code.replace("GeneratedScene(Scene)", "GeneratedScene(ThreeDScene)"))
    assert not _play_ends(a.code.replace("self.play(", "self.add_updater("))
    changed = a.model_copy(update={"code": a.code.replace("#58a6ff", "#000000")})
    assert changed.code != a.code and set(ka).isdisjoint(keys(changed))


def test_bounded_immutable_cache(monkeypatch):
    monkeypatch.setattr("app.rendering.preview_sections.section_config_clear", lambda: True)
    monkeypatch.setattr("app.rendering.preview_sections.MAX_BYTES", 4)
    c = compile_example("geometry_circle")
    cache = PreviewSections()
    monkeypatch.delenv("MANIM_STUDIO_PREVIEW_SECTIONS", raising=False)
    assert not cache.plan(c.code, ident(c), None, ("p", "s"))
    monkeypatch.setenv("MANIM_STUDIO_PREVIEW_SECTIONS", "1")
    plan = cache.plan(c.code, ident(c), None, ("p", "s"))
    assert plan
    plan.fresh = {0: Clip(b"123", "a"), 1: Clip(b"456", "b")}
    cache.publish(plan)
    assert cache.size == 3 and list(cache.entries) == [plan.keys[1]]
    monkeypatch.setenv("MANIM_STUDIO_PREVIEW_SECTIONS", "0")
    assert not cache.plan(c.code, ident(c), None, ("p", "s"))


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="native FFmpeg required")
@pytest.mark.parametrize("scene", ["animation_stagger_two_reveals", "geometry_circle"])
def test_changed_tail_matches_every_cold_frame(scene, tmp_path, monkeypatch):
    monkeypatch.setenv("MANIM_STUDIO_WARM_RENDERER", "0")
    monkeypatch.setenv("MANIM_STUDIO_PREVIEW_SECTIONS", "1")
    a, b = [compile_example(scene, d) for d in (.5, 1.0)]
    assert len(_play_ends(a.code)) == 2

    def run(c, manager, directory, *, sections=True):
        monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(directory))
        with patch("app.rendering.preview.record_telemetry") as metrics:
            image, _ = manager.preview_frame(c.code, .25, ir_digest=c.ir_digest, compiler=c.compiler_version,
                                              profile=c.render_profile.model_dump(by_alias=True), section_scope=("p", "s") if sections else None,
                                              compiled_source_hash=hashlib.sha256(c.code.encode()).hexdigest())
        data = next((m.kwargs for m in metrics.call_args_list if m.args == ("preview_sections",)), None)
        assert (data is not None) == sections
        matches = []
        for manifest in (directory / "previews").glob("*/manifest.json"):
            content = json.loads(manifest.read_bytes())
            if content["identity"]["irDigest"] == c.ir_digest:
                assert content["environmentStable"] and content["verification"]["decoded"]
                matches.append(manifest.parent / content["artifact"])
        assert len(matches) == 1
        ffmpeg = shutil.which("ffmpeg")
        frames = subprocess.check_output([ffmpeg, "-nostdin", "-v", "error", "-i", str(matches[0]), "-map", "0:v:0",
                                          "-f", "framemd5", "-"], timeout=45)
        return data, image, frames

    manager, cold = RenderManager(queue_mode="local"), RenderManager(queue_mode="local")
    try:
        first, _, _ = run(a, manager, tmp_path / "edited")
        edited, img, frames = run(b, manager, tmp_path / "edited")
        with tempfile.TemporaryDirectory(prefix="ms-stock-") as reference_dir:
            reference, ref_img, ref_frames = run(b, cold, Path(reference_dir), sections=False)
        assert first["published"] == 2, first
        assert reference is None and (first["hits"], edited["hits"]) == (0, 1)
        assert frames == ref_frames and img == ref_img
    finally:
        manager.shutdown()
        cold.shutdown()


def test_section_loader_runs_only_verified_bytes(tmp_path):
    source = tmp_path / "scene.py"
    source.write_text("value = 1", encoding="utf-8")
    checked = verified_loader(source, hashlib.sha256(b"value = 1").hexdigest())
    source.write_text("value = 2", encoding="utf-8")
    try:
        assert checked(source).value == 1
    finally:
        sys.modules.pop("_manim_studio_verified_preview", None)
    with pytest.raises(RuntimeError, match="changed"):
        verified_loader(source, hashlib.sha256(b"value = 1").hexdigest())
