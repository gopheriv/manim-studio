"""Muted and solo blocks are left out of the video, and what the editor stores about them changes nothing else."""
from __future__ import annotations

import re
from pathlib import Path

from app.bypass import active_scene, bypassed_nodes
from app.catalog.capabilities import STAGE_HANDLES, all_capabilities
from app.catalog.release import capability_issues
from app.compiler import compile_analysis
from app.ir import migrate_editor_scene
from app.schemas import NodeGraph, SceneConfig, TimelineEvent

NODES = {"axes": "geometry.axes", "curve": "geometry.function_graph", "t": "reactive.scalar_tracker",
         "point": "reactive.point_on_graph", "circle": "geometry.circle", "show_axes": "animation.create",
         "show_curve": "animation.create", "show_point": "animation.create", "show_circle": "animation.create",
         "move": "animation.animate_tracker"}
WIRES = [("axes", "object", "curve", "axes"), ("axes", "object", "point", "axes"), ("t", "tracker", "point", "tracker"),
         ("axes", "object", "show_axes", "object"), ("curve", "object", "show_curve", "object"),
         ("point", "object", "show_point", "object"), ("circle", "object", "show_circle", "object"),
         ("t", "tracker", "move", "tracker")]


def scene(**marks) -> tuple[NodeGraph, list[TimelineEvent]]:
    graph = NodeGraph.model_validate({
        "nodes": [{"id": name, "componentId": block, **({"bypass": marks[name]} if name in marks else {})}
                  for name, block in NODES.items()],
        "edges": [{"id": f"{a}-{b}", "source": a, "sourceHandle": out, "target": b, "targetHandle": port}
                  for a, out, b, port in WIRES]})
    order = ["show_axes", "show_curve", "show_point", "move", "show_circle"]
    return graph, [TimelineEvent(id=name, nodeId=name, start=index, duration=1) for index, name in enumerate(order)]


def left(**marks) -> set[str]:
    graph, _ = scene(**marks)
    return {node.id for node in graph.nodes} - bypassed_nodes(graph)


def test_a_scene_without_marks_is_not_touched():
    graph, timeline = scene()
    assert active_scene(graph, timeline) == (graph, timeline)
    assert active_scene(graph, timeline)[0] is graph
    assert all("bypass" not in node for node in graph.model_dump(mode="json", by_alias=True)["nodes"])


def test_a_muted_block_takes_along_what_needs_it():
    assert left(curve="mute") == set(NODES) - {"curve", "show_curve"}
    assert left(show_curve="mute") == set(NODES) - {"show_curve"}
    assert left(axes="mute") == {"t", "circle", "show_circle", "move", "curve", "show_curve"}  # A graph works without axes.
    graph, timeline = scene(circle="mute")
    kept, events = active_scene(graph, timeline)
    assert [event.node_id for event in events] == ["show_axes", "show_curve", "show_point", "move"]
    assert all(node.bypass is None for node in kept.nodes) and graph.nodes[4].bypass == "mute"


def test_solo_keeps_what_the_block_is_made_of_and_its_animations():
    assert left(point="solo") == {"axes", "t", "point", "show_axes", "show_point", "move"}
    assert left(circle="solo") == {"circle", "show_circle"}
    assert left(point="solo", move="mute") == {"axes", "t", "point", "show_axes", "show_point"}


def test_the_compiled_scene_is_the_scene_without_the_muted_blocks():
    config = SceneConfig()
    marked = migrate_editor_scene(*scene(circle="mute"), config)
    graph, timeline = active_scene(*scene(circle="mute"))
    plain = migrate_editor_scene(graph, timeline, config)
    assert marked.ir.digest() == plain.ir.digest() != migrate_editor_scene(*scene(), config).ir.digest()
    assert "Circle(" not in compile_analysis(marked).code


def test_every_block_states_its_capabilities():
    assert capability_issues() == []
    known = all_capabilities()
    assert known["geometry.circle"] == {"dimension": "2d", "requiresTex": False, "opengl": True, "previewSupport": "exact",
                                        "stageEditable": True, "placement": "free", "costHint": "fast", "bindable": ["radius", "color"]}
    assert known["reactive.point_on_graph"]["placement"] == "anchored"
    assert (known["three_d.sphere"]["placement"], known["three_d.sphere"]["costHint"]) == ("fixed", "heavy")
    assert known["typography.formula"]["requiresTex"] and known["typography.formula"]["previewSupport"] == "approximate"
    assert known["animation.create"]["dimension"] == "both"
    gizmos = (Path(__file__).parents[3] / "apps/web/src/stage/gizmos.ts").read_text(encoding="utf-8")
    table = gizmos.split("GIZMO_SHAPES", 1)[1].split("};", 1)[0]
    assert set(re.findall(r"'([a-z_]+\.[a-z_]+)':", table)) == STAGE_HANDLES
