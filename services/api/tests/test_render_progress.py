"""Progress that people see, and the limits that stop a hung render without killing a slow one."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.config import render_ceiling_seconds
from app.rendering.progress import (
    Block,
    ProgressReader,
    RenderLimits,
    RenderStalled,
    RenderTimeLimit,
    ScenePlan,
    finalize_seconds,
    parse_manim_output,
    render_limits,
    scene_plan,
)
from app.schemas import SourceMapEntry

CODE = '''from manim import *
class GeneratedScene(ThreeDScene):
    def construct(self):
        a = Circle()
        self.play(Create(a))
        self.wait(1.0)
        self.play(AnimationGroup(
            FadeIn(b),
            FadeOut(a),
            lag_ratio=0,
        ))
'''


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def reader(tmp_path, plan, limits=None):
    clock = Clock()
    log = tmp_path / "render.log"
    log.write_bytes(b"")
    return ProgressReader(plan, tmp_path, log, limits or RenderLimits(90, 180, 240, 900), clock=clock), clock


def draw(tmp_path, value, clock, at, **raw):
    clock.now = at
    (tmp_path / "progress.json").write_text(json.dumps({"phase": "animating", "completed": 0, "reused": 0, "line": 5, **raw}))
    value.poll()


def test_the_plan_names_the_blocks_of_every_animation():
    metadata = {"renderProfile": {"frameRate": 30, "quality": "production"},
                "timeline": [{"id": "e1", "nodeId": "draw", "start": 0, "duration": 1}, {"id": "e3", "nodeId": "in", "start": 2, "duration": 1.5}],
                "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"}, {"id": "draw", "componentId": "animation.create"},
                                    {"id": "in", "componentId": "animation.fade_in"}, {"id": "out", "componentId": "animation.fade_out"}],
                          "edges": [{"source": "circle", "target": "draw"}]}}
    entries = [SourceMapEntry(startLine=line, endLine=line, nodeId=node, eventId=event, operation="x")
               for line, node, event in ((4, "circle", None), (5, "draw", "e1"), (8, "in", "e3"), (9, "out", "e4"))]
    plan = scene_plan(CODE, entries, metadata)
    assert (plan.animations, plan.frames, plan.seconds, plan.three_d) == (3, 105, 3.5, True)
    assert plan.blocks[5].label.endswith("· Circle") and plan.blocks[5].event_id == "e1"
    assert plan.blocks[6] == Block("Wait", "") and plan.blocks[7].node_id == "in" and plan.blocks[7].label.endswith("and 1 more")
    looped = CODE.replace("        self.wait(1.0)\n", "        for _ in range(3):\n            self.wait(1.0)\n")
    assert scene_plan(looped, entries, metadata).animations is None


def test_progress_only_rises_and_estimates_the_time_left(tmp_path):
    value, clock = reader(tmp_path, ScenePlan(animations=4, seconds=10, frames=100, blocks={5: Block("Create · Circle", "draw")}))
    assert value.progress() is None and value.due() is None
    seen = []
    for at, frames, completed in ((1, 0, 0), (2, 10, 0), (3, 20, 1), (4, 30, 1)):
        draw(tmp_path, value, clock, at, frames=frames, drawn=frames, completed=completed)
        seen.append(value.due())
    assert [item.percent for item in seen] == [0, 10, 20, 30]
    last = seen[-1]
    assert (last.frames_per_second, last.eta_seconds, last.current_label, last.current_node_id) == (10, 7, "Create · Circle", "draw")
    assert (last.completed_animations, last.total_animations) == (1, 4)
    clock.now = 4.3
    assert value.due() is None  # At most one update a second.
    draw(tmp_path, value, clock, 6, frames=12, drawn=12)  # A file that went backwards never moves the bar back.
    assert value.progress().percent == 30
    draw(tmp_path, value, clock, 7, frames=300, drawn=300, completed=9)
    assert value.progress().percent == 99 and value.progress().completed_animations == 4
    draw(tmp_path, value, clock, 8, phase="encoding", frames=300, drawn=300, completed=4)
    assert value.progress().eta_seconds is None and value.progress().current_label is None


def test_reused_animations_count_as_progress_but_not_as_speed(tmp_path):
    value, clock = reader(tmp_path, ScenePlan(animations=2, frames=200))
    draw(tmp_path, value, clock, 0, frames=0, drawn=0)
    draw(tmp_path, value, clock, 2, frames=120, drawn=20, completed=1, reused=1)
    progress = value.progress()
    assert (progress.percent, progress.frames_per_second, progress.eta_seconds, progress.cache_reused_animations) == (60, 10, 8, 1)


def test_manims_own_bars_are_read_when_there_is_no_progress_file(tmp_path):
    bar = "Animation 12: Create(A):  58%|####  | 14/24 [00:02<00:01, 6.36it/s]"
    assert parse_manim_output("Waiting 11: 100%|##|\r\x1b[31m" + bar) == (12, .58)
    assert parse_manim_output("Animation 3 : Partial movie file written") is None
    value, clock = reader(tmp_path, ScenePlan(animations=20, frames=100))
    clock.now = 1
    (tmp_path / "render.log").write_text(bar, encoding="utf-8")
    value.poll()
    assert value.progress().percent == pytest.approx(62.9) and value.progress().completed_animations == 12


def test_a_silent_process_is_stopped_and_says_where_it_was(tmp_path):
    plan = ScenePlan(animations=31, frames=1000, blocks={5: Block("Rotate · Cube", "spin")})
    value, clock = reader(tmp_path, plan, RenderLimits(90, 180, 600, 900))
    clock.now = 170
    value.check()  # Starting Manim and typesetting formulas may take longer than one frame.
    draw(tmp_path, value, clock, 171, frames=500, drawn=500, completed=20)
    clock.now = 260
    value.check()
    clock.now = 262
    with pytest.raises(RenderStalled, match=r"at animation 21 of 31 \(Rotate · Cube\): no new frame for 91 seconds"):
        value.check()
    log_only, clock = reader(tmp_path / "..", plan)
    clock.now = 181
    with pytest.raises(RenderStalled, match="before the first animation"):
        log_only.check()


def test_a_slow_render_continues_past_the_first_limit_while_it_will_finish(tmp_path):
    value, clock = reader(tmp_path, ScenePlan(animations=1, frames=1000))
    draw(tmp_path, value, clock, 230, frames=400, drawn=400)
    draw(tmp_path, value, clock, 245, frames=425, drawn=425)  # 1.7 frames a second: 345 seconds left, 590 in all.
    value.check()
    draw(tmp_path, value, clock, 246, frames=426, drawn=426)
    draw(tmp_path, value, clock, 270, frames=427, drawn=427)
    draw(tmp_path, value, clock, 280, frames=428, drawn=428)  # 0.1 frames a second: this cannot finish in 15 minutes.
    with pytest.raises(RenderTimeLimit, match=r"limit of 280 seconds .*, with 43% drawn\."):
        value.check()


def test_limits_follow_the_scene_and_the_place_it_runs(monkeypatch):
    for name in ("RENDER_MAX_SECONDS", "RENDER_STALL_SECONDS", "ACCESS_MODE", "RENDER_SANDBOX"):
        monkeypatch.delenv(f"MANIM_STUDIO_{name}", raising=False)
    manager = SimpleNamespace(timeout_seconds=240, ceiling_seconds=900)
    small, large = ScenePlan(frames=300), ScenePlan(frames=5400, pixels=1920 * 1080, three_d=True)
    assert render_limits(manager, small, observable=True) == RenderLimits(90, 180, 240, 900)
    assert render_limits(manager, large, observable=True).total == 900
    assert render_limits(manager, small, observable=False) == RenderLimits(None, None, 900, 900)
    assert render_ceiling_seconds("local", 240) == 900 and render_ceiling_seconds("local", 1200) == 1200
    assert render_ceiling_seconds("worker", 240) == 240
    monkeypatch.setenv("MANIM_STUDIO_RENDER_SANDBOX", "required")
    assert render_ceiling_seconds("local", 600) == 600
    monkeypatch.setenv("MANIM_STUDIO_RENDER_MAX_SECONDS", "1800")
    assert render_ceiling_seconds("local", 600) == 1800
    assert [finalize_seconds(value) for value in (1, 60, 9999)] == [120, 300, 1800]
