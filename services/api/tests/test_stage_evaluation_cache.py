"""Parity and invalidation contracts of the approximate-stage evaluate and batch endpoints."""
from __future__ import annotations

import copy
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.account_context import account_id
from app.expression_values import _parsed_expression, parse_expression
from app.ir import migrate_editor_scene
from app.main import app
from app.routers import graphs
from app.scene_evaluator import _TraceHistory, evaluate_scene
from app.schemas import PreviewFrameRequest
from app.verification.safe_expression import InvalidExpression


def orbit() -> dict:
    document = json.loads((Path(__file__).resolve().parents[3] / "examples/reactive_trace_an_orbit.json").read_text(encoding="utf-8"))
    return {k: document[k] for k in ("graph", "timeline", "scene")}


def reference(data: dict, times: list[float]) -> list[dict]:
    req = PreviewFrameRequest.model_validate(data)
    analysis = migrate_editor_scene(req.graph, req.timeline, req.scene)
    assert analysis.ir is not None, analysis.validation.issues
    return [evaluate_scene(analysis.ir, t).model_dump(mode="json", by_alias=True) for t in times]


@pytest.fixture(autouse=True)
def clear_caches():
    graphs._evaluation_cache.clear()
    _parsed_expression.cache_clear()
    yield
    graphs._evaluation_cache.clear()
    _parsed_expression.cache_clear()


@contextmanager
def owner(identity):
    token = account_id.set(identity)
    try:
        yield
    finally:
        account_id.reset(token)


def test_a_known_scene_is_evaluated_by_its_digest_alone_and_only_for_its_owner():
    data = orbit()
    client = TestClient(app)
    first = client.post("/api/graphs/evaluate", json={**data, "time": .5}).json()
    by_digest = client.post("/api/graphs/evaluate-digest", json={"digest": first["irDigest"], "times": [.5, 2.25]})
    assert by_digest.status_code == 200
    assert by_digest.json()["frames"] == reference(data, [.5, 2.25])

    graphs._evaluation_cache.clear()
    assert client.post("/api/graphs/evaluate-digest", json={"digest": first["irDigest"], "times": [.5]}).status_code == 404
    # What another account evaluated stays unknown to this one.
    with owner("somebody"):
        graphs.evaluate_graph(PreviewFrameRequest.model_validate({**data, "time": 0}))
        assert graphs.evaluate_known_scene(graphs.EvaluateDigestRequest(digest=first["irDigest"], times=[0])).frames
    assert client.post("/api/graphs/evaluate-digest", json={"digest": first["irDigest"], "times": [.5]}).status_code == 404
    for wrong in ({"digest": "x", "times": [0]}, {"digest": first["irDigest"], "times": []}, {"digest": first["irDigest"], "times": [0] * 9}):
        assert client.post("/api/graphs/evaluate-digest", json=wrong).status_code == 422


@pytest.mark.parametrize("trail", [0, 0.63])
def test_batch_matches_stateless_evaluation_for_monotonic_arbitrary_and_reverse_seeks(trail):
    data = orbit()
    data["graph"]["nodes"][3]["parameters"]["trail_seconds"] = trail
    client = TestClient(app)
    # Off-grid times, action boundaries, repeated timestamps, backward seeks and duration clamping.
    for times in ([0, .0241, .25, .9723, 1.0015, 1.975, 2.50000001, 3.0], [3.1, 2.5, 0, .97, .97, 1.1]):
        result = client.post("/api/graphs/evaluate-batch", json={**data, "times": times})
        assert result.status_code == 200, result.text
        assert result.json()["frames"] == reference(data, list(times))
        single = client.post("/api/graphs/evaluate", json={**data, "time": times[1]})
        assert single.json() == result.json()["frames"][1]


def test_cached_trace_of_live_group_uses_outer_frame_geometry():
    data = orbit()
    data["graph"]["nodes"] += [{"id": "group", "componentId": "geometry.group"},
                               {"id": "fixed_dot", "componentId": "geometry.dot", "parameters": {"x": -4, "y": -3}}]
    data["graph"]["edges"] += [
        {"id": "member-1", "source": "point", "target": "group", "targetHandle": "objects"},
        {"id": "member-2", "source": "fixed_dot", "target": "group", "targetHandle": "objects"},
    ]
    next(e for e in data["graph"]["edges"] if e["target"] == "trail")["source"] = "group"
    times = [.33, .66, .9, 1.2, .48]
    expected = reference(data, times)
    traces = [next(o["paths"] for o in frame["objects"] if o["nodeId"] == "trail") for frame in expected]
    assert traces[0][0][0] != traces[1][0][0]  # same sample time, different outer geometry
    response = TestClient(app).post("/api/graphs/evaluate-batch", json={**data, "times": times})
    assert response.status_code == 200, response.text
    assert response.json()["frames"] == expected


def test_ir_cache_reuses_ids_and_rejects_stale_edits_and_other_owners():
    data = orbit()
    for event in data["timeline"]:
        del event["id"]  # The request model assigns UUIDs; lowering derives stable node-based IDs.
    def make(body):
        return PreviewFrameRequest.model_validate({**body, "time": .74})

    with patch.object(graphs, "migrate_editor_scene", wraps=migrate_editor_scene) as lower, owner("alice"):
        initial = make(data)
        a = graphs._prepared_evaluation(initial)
        signature = a.at(.74).ir_digest
        assert a is graphs._prepared_evaluation(make(data))
        layout = copy.deepcopy(data)
        layout["graph"]["nodes"][0]["position"] = {"x": 755, "y": 81}
        assert a is graphs._prepared_evaluation(make(layout))
        assert lower.call_count == 1
        # Pydantic source models remain caller-owned even after a cache admission.
        initial.scene.background = "#FF0099"
        initial.graph.nodes[1].parameters["expression"] = "3*a"
        assert a.at(.74).ir_digest == signature
        for kind in ["parameter", "time", "explicit id", "scene", "wire"]:
            changed = copy.deepcopy(data)
            if kind == "parameter":
                changed["graph"]["nodes"][1]["parameters"]["expression"] = "3*a"
            elif kind == "time":
                changed["timeline"][3]["duration"] = 2.1
            elif kind == "explicit id":
                changed["timeline"][0]["id"] = initial.timeline[0].id
            elif kind == "scene":
                changed["scene"]["background"] = "#111234"
            else:
                changed["graph"]["edges"][2]["id"] = "new-wire-id"
            plan = graphs._prepared_evaluation(make(changed))
            assert plan is not a
            assert plan.at(.74).ir_digest != signature
        assert lower.call_count == 6
        with owner("bob"):
            b = graphs._prepared_evaluation(make(data))
            assert b is not a
            assert b.at(.74) == a.at(.74)
        assert a is graphs._prepared_evaluation(make(data))  # Alice's entry survives.
        assert lower.call_count == 7


def test_large_scenes_are_not_retained_and_lru_evicts(monkeypatch):
    req = PreviewFrameRequest.model_validate(orbit())
    monkeypatch.setattr(graphs, "_MAX_EVALUATION_ENTRIES", 2)
    with owner("alice"):
        first = graphs._prepared_evaluation(req)
    for ident in ["bob", "alice", "third"]:
        with owner(ident):
            graphs._prepared_evaluation(req)
    assert len(graphs._evaluation_cache) == 2
    assert {k[0] for k in graphs._evaluation_cache} == {"alice", "third"}
    assert all(len(k[1]) == 32 for k in graphs._evaluation_cache)  # Keys are digests, not raw input.
    with owner("alice"):
        assert graphs._prepared_evaluation(req) is first

    graphs._evaluation_cache.clear()
    monkeypatch.setattr(graphs, "_MAX_EVALUATION_BYTES", 1)
    assert graphs._prepared_evaluation(req).at(.21) == first.at(.21)
    assert not graphs._evaluation_cache


    # Compact input can expand on lowering: enforce the limit on both sides.
    monkeypatch.setattr(graphs, "_MAX_EVALUATION_BYTES", first.canonical_size - 1)
    assert graphs._evaluation_key(req) is not None
    assert graphs._prepared_evaluation(req).at(.21) == first.at(.21)
    assert not graphs._evaluation_cache


def test_batch_bounds_and_invalid_graph_diagnostics_match_single():
    client = TestClient(app)
    data = orbit()
    for times in [[], [0] * 9, [-.1], [3600.1], ["nan"]]:
        assert client.post("/api/graphs/evaluate-batch", json={**data, "times": times}).status_code == 422
    data["graph"]["nodes"][0]["componentId"] = "missing.component"
    for _ in range(2):
        batch = client.post("/api/graphs/evaluate-batch", json={**data, "times": [0, 1]})
        single = client.post("/api/graphs/evaluate", json={**data, "time": 0})
        assert batch.status_code == single.status_code == 422
        assert batch.json()["detail"] == single.json()["detail"]
    assert not graphs._evaluation_cache


def test_exact_sample_bounds_rewind_and_stale_concurrent_publish(monkeypatch):
    history = _TraceHistory()
    monkeypatch.setattr(history, "CAPACITY", 4)
    calls = []
    def sample(source, t):
        calls.append(t)
        return t, t + 1

    def probe(t, samples, base=b""):
        return history.centers(history.begin_frame(t), "p", base, samples, sample)
    assert probe(1, [0, .5, 1]) == [(0, 1), (.5, 1.5), (1, 2)]
    old = history.begin_frame(2)
    assert probe(2, [.5, 1, 1.5, 2])[-1] == (2, 3)
    assert calls == [0, .5, 1, 1.5, 2]
    assert len(history._points) == 4
    probe(2, [1], b"changed base")
    probe(.5, [.5])
    assert calls[-2:] == [1, .5]
    assert len(history._points) == 1
    assert history.centers(old, "p", b"", [1.5], sample) == [(1.5, 2.5)]
    assert len(history._points) == 1  # A concurrent old frame cannot repopulate after a rewind.


def test_expression_grammar_variables_and_retained_memory_bound():
    assert parse_expression("x*x", {"x"}) is parse_expression("x*x", {"x"})
    with pytest.raises(InvalidExpression):
        parse_expression("x*x", {"t"})  # Same source does not bypass the other variable scope.
    for i in range(272):
        parse_expression(str(i), {"x"})
    assert _parsed_expression.cache_info().currsize == 256
    misses = _parsed_expression.cache_info().misses
    parse_expression("x" + " " * 1024, {"x"})
    assert _parsed_expression.cache_info().misses == misses


def test_parallel_frames_are_isolated_on_rewinds():
    data = orbit()
    scene = graphs._prepared_evaluation(PreviewFrameRequest.model_validate(data))
    times = [.91, .54, .7, .75, .36, 1.0, .924, .8]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = [frame.model_dump(mode="json", by_alias=True) for frame in pool.map(scene.at, times)]
    assert results == reference(data, times)
