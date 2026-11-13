"""Generated invariants for the editor graph, canonical IR, and compiler boundary."""
from __future__ import annotations

import ast
from collections import defaultdict

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.compiler import compile_graph, compile_ir
from app.graph_patches import PatchApplication, PatchConflict, apply_graph_patch, propose_patch
from app.ir import AnimationSceneIR, migrate_editor_scene, to_editor_scene
from app.schemas import GraphEdge, GraphNode, GraphRequest, NodeGraph, Position

PROPERTY_SETTINGS = settings(max_examples=60, derandomize=True, deadline=None)


@st.composite
def object_dags(draw) -> NodeGraph:
    suffix = draw(st.sampled_from(["", "_", "-", "_x2d_"]))
    leaf_count = draw(st.integers(2, 6))
    group_count = draw(st.integers(2, 6))
    nodes = [
        GraphNode(id=f"shape{suffix}{index}", componentId=draw(st.sampled_from(
            ["geometry.circle", "geometry.dot", "geometry.square"])))
        for index in range(leaf_count)
    ]
    edges = []
    for index in range(group_count):
        group_id = f"group{suffix}{index}"
        available = [node.id for node in nodes]
        members = draw(st.lists(st.sampled_from(available), min_size=1, max_size=min(4, len(available)), unique=True))
        if index == 0:
            # Keep at least one ordered multi-input and one dependency between groups.
            members = list(dict.fromkeys([*available[:2], *members]))
        elif index == 1:
            members = list(dict.fromkeys([available[-1], *members]))
        edges.extend(GraphEdge(id=f"{group_id}-{member}", source=member, target=group_id, targetHandle="objects")
                     for member in members)
        nodes.append(GraphNode(id=group_id, componentId="geometry.group"))
    return NodeGraph(nodes=nodes, edges=edges)


def editor_ir(request: GraphRequest) -> AnimationSceneIR:
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene)
    assert analysis.ir is not None, analysis.validation.issues
    return analysis.ir


@PROPERTY_SETTINGS
@given(graph=object_dags(), data=st.data())
def test_equivalent_dags_compile_to_identical_canonical_ir_and_python(graph: NodeGraph, data):
    request = GraphRequest(graph=graph)
    nodes = list(data.draw(st.permutations(graph.nodes), label="canvas order"))
    nodes[0] = nodes[0].model_copy(update={"position": Position(x=321, y=-19)})
    incoming = defaultdict(list)
    for edge in graph.edges:
        incoming[edge.target].append(edge)
    # Connections to different groups can move freely. Members of one group keep their order.
    targets = data.draw(st.permutations(tuple(incoming)), label="order of destination groups")
    reordered = GraphRequest(graph=NodeGraph(nodes=nodes, edges=[edge for target in targets for edge in incoming[target]]))

    ir = editor_ir(request)
    serialized = ir.canonical_bytes()
    assert editor_ir(reordered).canonical_bytes() == serialized
    restored = AnimationSceneIR.model_validate_json(serialized)
    assert restored.canonical_bytes() == serialized
    assert restored.digest() == ir.digest()
    assert editor_ir(to_editor_scene(restored)).canonical_bytes() == serialized

    result = compile_graph(request.graph, request.timeline, request.scene)
    assert result.valid, result.issues
    assert result == compile_graph(reordered.graph, reordered.timeline, reordered.scene)
    assert result == compile_ir(restored)
    code = result.code
    assert code is not None
    compile(code, "<generated scene>", "exec")
    lines = {entry.node_id: entry.start_line for entry in result.source_map}
    assignments = {entry.lineno: entry for entry in ast.walk(ast.parse(code)) if isinstance(entry, ast.Assign)}
    for target, edges in incoming.items():
        assert all(lines[edge.source] < lines[target] for edge in edges)
        group = assignments[lines[target]].value
        assert isinstance(group, ast.Call)
        expected = [assignments[lines[edge.source]].targets[0].id for edge in edges]
        assert [argument.id for argument in group.args] == expected


@PROPERTY_SETTINGS
@given(graph=object_dags())
def test_cycle_in_an_otherwise_valid_dag_prevents_emission(graph: NodeGraph):
    first, second, *_ = [node.id for node in graph.nodes if node.component_id == "geometry.group"]
    graph.edges.append(GraphEdge(id="back-edge", source=second, target=first, targetHandle="objects"))
    request = GraphRequest(graph=graph)
    result = compile_graph(graph, request.timeline, request.scene)
    assert not result.valid
    assert result.code is None
    assert {issue.code for issue in result.issues} == {"graph.cycle"}


@pytest.mark.parametrize(
    ("component", "output"),
    [
        ("reactive.scalar_tracker", "tracker"),
        ("algebra.matrix_value", "matrix"),
        ("geometry.dot", "point"),
    ],
)
@PROPERTY_SETTINGS
@given(graph=object_dags(), data=st.data())
def test_mismatched_port_types_are_rejected_inside_valid_dags(component: str, output: str, graph: NodeGraph, data):
    target = data.draw(st.sampled_from([node.id for node in graph.nodes if node.component_id == "geometry.group"]))
    graph.nodes.append(GraphNode(id="wrong-type", componentId=component))
    graph.edges.append(GraphEdge(id="wrong-wire", source="wrong-type", sourceHandle=output,
                                 target=target, targetHandle="objects"))
    request = GraphRequest(graph=graph)
    result = compile_graph(graph, request.timeline, request.scene)
    assert not result.valid
    assert result.code is None
    assert [(issue.code, issue.edge_id) for issue in result.issues] == [("edge.type_mismatch", "wrong-wire")]


@pytest.mark.parametrize("offset", [-1, 0, 1], ids=["overlap", "touching", "gap"])
@PROPERTY_SETTINGS
@given(start=st.integers(0, 60), duration=st.integers(2, 25), next_duration=st.integers(1, 25),
       same_target=st.booleans(), reversed_events=st.booleans(), legacy_event=st.booleans())
def test_shared_motion_conflicts_only_for_overlapping_half_open_intervals(
    offset: int, start: int, duration: int, next_duration: int, same_target: bool, reversed_events: bool,
    legacy_event: bool,
):
    second_start = start + duration + offset
    second_target = "a" if same_target else "b"
    first_event_id = "event:second" if legacy_event else "one"
    second_event = {"nodeId": "second", "start": second_start / 10, "duration": next_duration / 10}
    if not legacy_event:
        second_event["id"] = "two"
    request = GraphRequest.model_validate({
        "graph": {
            "nodes": [{"id": "a", "componentId": "geometry.dot"}, {"id": "b", "componentId": "geometry.dot"},
                      {"id": "first", "componentId": "animation.shift"}, {"id": "second", "componentId": "animation.move_to"}],
            "edges": [{"id": "first-wire", "source": "a", "target": "first"},
                      {"id": "second-wire", "source": second_target, "target": "second"}],
        },
        "timeline": [{"id": first_event_id, "nodeId": "first", "start": start / 10, "duration": duration / 10},
                     second_event],
    })
    if reversed_events:
        request.timeline.reverse()
    result = compile_graph(request.graph, request.timeline, request.scene)
    second_event_id = "event:second:" if legacy_event else "two"
    if same_target and offset < 0:
        issue, = result.issues
        assert not result.valid and result.code is None
        assert (issue.code, issue.event_id, issue.related_event_id) == (
            "timeline.resource_conflict", second_event_id, first_event_id,
        )
        assert (issue.target_id, issue.property, issue.start, issue.end) == (
            "a", "position", second_start / 10, (start + duration) / 10,
        )
    else:
        assert result.valid, result.issues
        assert result == compile_graph(request.graph, list(reversed(request.timeline)), request.scene)
        ir = editor_ir(request)
        assert {event.node_id: event.id for event in ir.events} == {"first": first_event_id, "second": second_event_id}
        assert result == compile_ir(AnimationSceneIR.model_validate_json(ir.canonical_bytes()))


@PROPERTY_SETTINGS
@given(graph=object_dags(), radius=st.integers(1, 6))
def test_patch_replays_ordered_inputs_and_rejects_a_stale_canvas_snapshot(graph: NodeGraph, radius: int):
    base = GraphRequest(graph=graph)
    candidate = base.model_copy(deep=True)
    first = candidate.graph.nodes[0]
    candidate.graph.nodes[0] = first.model_copy(update={
        "component_id": "geometry.circle", "parameters": {"radius": radius},
    })
    first_edge, second_edge = candidate.graph.edges[:2]
    candidate.graph.edges[:2] = [second_edge, first_edge]
    patch = propose_patch(base, candidate, reason="Change the first shape and reorder the first two group members.")
    assert editor_ir(base).digest() != editor_ir(candidate).digest()

    applied = apply_graph_patch(PatchApplication(graph=base.graph, timeline=base.timeline, scene=base.scene, patch=patch))
    assert applied.graph == candidate.graph
    assert applied.ir_digest == editor_ir(candidate).digest()
    assert base.graph.edges[0] == first_edge

    stale = base.graph.model_copy(deep=True)
    stale.nodes[0].position.x += 1
    with pytest.raises(PatchConflict):
        apply_graph_patch(PatchApplication(graph=stale, timeline=base.timeline, scene=base.scene, patch=patch))


@PROPERTY_SETTINGS
@given(x=st.integers(-6, 6), y=st.integers(-6, 6), radius=st.integers(1, 6),
       cells=st.tuples(*(st.integers(-4, 4) for _ in range(4))), wrong_claim=st.booleans())
def test_combined_geometry_and_matrix_claims_gate_compilation(
    x: int, y: int, radius: int, cells: tuple[int, int, int, int], wrong_claim: bool,
):
    a, b, c, d = cells
    request = GraphRequest.model_validate({
        "graph": {
            "nodes": [
                {"id": "point", "componentId": "geometry.dot", "parameters": {"x": x, "y": y}},
                {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": radius}},
                {"id": "placement", "componentId": "control.verify_point"},
                {"id": "matrix", "componentId": "algebra.matrix_value", "parameters": {"entries": [[a, b], [c, d]]}},
                {"id": "determinant", "componentId": "algebra.matrix_determinant"},
                {"id": "proof", "componentId": "control.verify_matrix",
                 "parameters": {"expected": [[str(a*d - b*c + int(wrong_claim))]]}},
            ],
            "edges": [
                {"id": "point-wire", "source": "point", "sourceHandle": "point",
                 "target": "placement", "targetHandle": "point"},
                {"id": "circle-wire", "source": "circle", "sourceHandle": "reference",
                 "target": "placement", "targetHandle": "reference"},
                {"id": "matrix-wire", "source": "matrix", "sourceHandle": "matrix",
                 "target": "determinant", "targetHandle": "matrix"},
                {"id": "claim-wire", "source": "determinant", "sourceHandle": "calculation",
                 "target": "proof", "targetHandle": "calculation"},
            ],
        },
    })
    inside = x*x + y*y <= radius*radius
    result = compile_graph(request.graph, request.timeline, request.scene)
    statuses = {finding.node_id: finding.status for finding in result.math_findings}
    assert statuses == {
        "placement": "verified" if inside else "disproved",
        "proof": "disproved" if wrong_claim else "verified",
    }
    assert result.valid == (inside and not wrong_claim)
    assert (result.code is not None) == result.valid
    assert {issue.node_id for issue in result.issues if issue.code == "math.disproved"} == {
        node for node, status in statuses.items() if status == "disproved"
    }
