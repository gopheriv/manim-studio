from __future__ import annotations

import json
import math
import subprocess
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from catalog_fixture_utils import execute_construct_without_render
from fastapi.testclient import TestClient

from app.compiler import compile_graph, compile_ir
from app.graph_patches import InvalidPatch, PatchApplication, apply_graph_patch, propose_patch
from app.ir import AnimationSceneIR, migrate_editor_scene
from app.main import app
from app.scene_evaluator import evaluate_scene
from app.schemas import GraphRequest, ProjectDocument, SymbolicClaim
from app.verification.math import verify_symbolic_claims
from app.verification.matrix import matrix_finding


def claim(expression: str, expected: str, **settings) -> SymbolicClaim:
    return SymbolicClaim.model_validate({"operation": "equivalent", "expression": expression, "expected": expected, **settings})


def derivative_scene() -> GraphRequest:
    path = Path(__file__).resolve().parents[3] / "examples" / "algebra_verify_derivative.json"
    project = ProjectDocument.model_validate_json(path.read_bytes())
    return GraphRequest(graph=project.graph, timeline=project.timeline, scene=project.scene)


def compile_scene(request: GraphRequest):
    return compile_graph(request.graph, request.timeline, request.scene)


class MathVerificationTests(unittest.TestCase):
    def test_point_derivative_and_proper_definite_integral_are_exact(self) -> None:
        proofs = verify_symbolic_claims([
            claim("x**2", "2", operation="derivative_at", point=1),
            claim("abs(x)", "1", operation="derivative_at", point=0),
            claim("x", "2", operation="definite_integral", interval=(0, 2)),
            claim("x", "3", operation="definite_integral", interval=(0, 2)),
            claim("1/x", "0", operation="definite_integral", interval=(-1, 1)),
        ])
        self.assertEqual([proof.status for proof in proofs], ["verified", "disproved", "verified", "disproved", "unknown"])

    def test_tangent_claim_tracks_the_drawn_line_and_nonuniform_axes(self) -> None:
        path = Path(__file__).resolve().parents[3] / "examples" / "calculus_verify_tangent.json"
        project = ProjectDocument.model_validate_json(path.read_bytes())
        request = GraphRequest(graph=project.graph, timeline=project.timeline, scene=project.scene)
        result = compile_scene(request)
        self.assertTrue(result.valid, result.issues)
        finding, = result.math_findings
        self.assertEqual((finding.status, finding.property, finding.source_node_id),
                         ("verified", "tangent_alignment", "curve"))
        ir = migrate_editor_scene(request.graph, request.timeline, request.scene).ir
        assert ir is not None
        constraint, = ir.constraints
        self.assertEqual(compile_ir(AnimationSceneIR.model_validate_json(ir.canonical_bytes())), result)
        forged = ir.model_copy(update={"constraints": (constraint.model_copy(update={"line_id": "curve"}),)})
        self.assertEqual(compile_ir(forged).issues[0].code, "ir.noncanonical")
        self.assertNotIn("check", {entry.node_id for entry in result.source_map})

        original = next(node.parameters for node in request.graph.nodes if node.id == "tangent")
        for start, end, message in [
            ([-1.5, -3], [1.5, 3], "direction differs"),
            ([-1.5, -1], [1.5, 3], "does not pass through"),
            ([0.75, 1], [1.5, 2], "beyond the endpoints"),
        ]:
            with self.subTest(message=message):
                candidate = request.model_copy(deep=True)
                line = next(node for node in candidate.graph.nodes if node.id == "tangent")
                line.parameters = {**original, "start": start, "end": end}
                failed = compile_scene(candidate)
                self.assertFalse(failed.valid)
                proof, = failed.math_findings
                self.assertEqual(proof.status, "disproved")
                self.assertIn(message, proof.message)

    def test_tangent_handles_a_cusp_a_hole_and_missing_axes(self) -> None:
        request = GraphRequest.model_validate({"graph": {
            "nodes": [{"id": "axes", "componentId": "geometry.number_plane",
                       "parameters": {"y_min": -3, "y_max": 3}},
                      {"id": "curve", "componentId": "geometry.function_graph", "parameters": {"expression": "abs(x)"}},
                      {"id": "line", "componentId": "geometry.line"},
                      {"id": "check", "componentId": "control.verify_tangent"}],
            "edges": [{"id": "axes-curve", "source": "axes", "target": "curve", "targetHandle": "axes"},
                      {"id": "curve-check", "source": "curve", "sourceHandle": "expression",
                       "target": "check", "targetHandle": "function"},
                      {"id": "line-check", "source": "line", "sourceHandle": "line",
                       "target": "check", "targetHandle": "line"}],
        }})
        cusp = compile_scene(request)
        self.assertFalse(cusp.valid)
        self.assertIn("one-sided slopes differ", cusp.math_findings[0].message)
        request.graph.nodes[1].parameters["expression"] = "x**2/x"
        hole = compile_scene(request)
        self.assertFalse(hole.valid)
        self.assertEqual(hole.math_findings[0].method, "domain_analysis")
        self.assertEqual(hole.math_findings[0].status, "disproved")
        request.graph.nodes[1].parameters["expression"] = "x**2"
        self.assertTrue(compile_scene(request).valid)
        request.graph.nodes[-1].parameters["at_x"] = 3
        self.assertEqual(compile_scene(request).math_findings[0].status, "error")
        request.graph.nodes[-1].parameters["at_x"] = 0
        request.graph.edges.pop(0)
        self.assertEqual(compile_scene(request).issues[0].code, "math.unsupported")
        request.graph.nodes[-1].parameters["allow_inconclusive"] = True
        continued = compile_scene(request)
        self.assertTrue(continued.valid, continued.issues)
        self.assertTrue(continued.math_findings[0].override)

    def test_path_position_claim_agrees_with_the_preview_in_physical_seconds(self) -> None:
        from manim import Dot

        fixtures = [
            ("projectile_path", {"speed": 10, "angle_degrees": 30, "gravity": 10},
             0.25, 1.0, [2.165063509, .9375], [], []),
            ("kinematic_path", {"duration": 2, "vy": 4, "ax": 8, "ay": 8},
             0.5, 2.0, [1, 1.75],
             [{"id": "gravity", "componentId": "physics.gravity", "parameters": {"g": 2}}],
             [{"id": "gravity-path", "source": "gravity", "sourceHandle": "acceleration",
               "target": "path", "targetHandle": "acceleration"}]),
            ("oscillation_path", {"center_x": 2, "center_y": 1, "amplitude": 3, "frequency": .5, "duration": 2},
             0.5, 2.0, [2, 1], [], []),
            ("spring_path", {"center_x": 2, "center_y": 1, "spring_constant": 8, "duration": math.pi},
             math.pi / 4, math.pi, [2, 1],
             [{"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}}],
             [{"id": "mass-path", "source": "mass", "sourceHandle": "mass", "target": "path", "targetHandle": "mass"}]),
        ]
        for kind, params, time, duration, expected, nodes, edges in fixtures:
            with self.subTest(path=kind):
                request = GraphRequest.model_validate({"graph": {
                    "nodes": [*nodes, {"id": "path", "componentId": f"physics.{kind}", "parameters": params},
                              {"id": "check", "componentId": "control.verify_path_position",
                               "parameters": {"time": time, "expected": expected, "tolerance": 0.000001}},
                              {"id": "dot", "componentId": "geometry.dot"},
                              {"id": "move", "componentId": "animation.move_along_path"}],
                    "edges": [*edges,
                              {"id": "proof", "source": "path", "sourceHandle": "trajectory",
                               "target": "check", "targetHandle": "trajectory"},
                              {"id": "dot-move", "source": "dot", "target": "move"},
                              {"id": "path-move", "source": "path", "target": "move", "targetHandle": "path"}],
                }, "timeline": [{"id": "travel", "nodeId": "move", "start": 0, "duration": 4}]})
                result = compile_scene(request)
                self.assertTrue(result.valid, result.issues)
                proof, = result.math_findings
                self.assertEqual((proof.status, proof.method, proof.source_node_id),
                                 ("verified", "numerical_tolerance", "path"))
                ir = migrate_editor_scene(request.graph, request.timeline, request.scene).ir
                self.assertIsNotNone(ir)
                self.assertEqual(compile_ir(AnimationSceneIR.model_validate_json(ir.canonical_bytes())), result)
                self.assertNotIn("check", {entry.node_id for entry in result.source_map})
                dot = next(item for item in evaluate_scene(ir, 4 * time / duration).objects if item.node_id == "dot")
                self.assertLess(math.dist(dot.position, expected), 1e-6)
                observed = []

                def sample(scene, observed=observed):
                    observed.append(next(item.get_center()[:2] for item in scene.mobjects if isinstance(item, Dot)))

                execute_construct_without_render(result.code, sample=sample)
                self.assertLess(math.dist(observed[0], expected), 1e-6)

    def test_false_path_claim_and_out_of_domain_time_stop_render_preflight(self) -> None:
        request = GraphRequest.model_validate({"graph": {
            "nodes": [{"id": "path", "componentId": "physics.kinematic_path", "parameters": {"ay": 0, "duration": 1}},
                      {"id": "check", "componentId": "control.verify_path_position",
                       "parameters": {"time": 1, "expected": [2.125, 0], "tolerance": 0.125}}],
            "edges": [{"id": "proof", "source": "path", "sourceHandle": "trajectory",
                       "target": "check", "targetHandle": "trajectory"}],
        }})
        valid = compile_scene(request)
        self.assertTrue(valid.valid, valid.issues)
        ir = migrate_editor_scene(request.graph, request.timeline, request.scene).ir
        assert ir is not None
        constraint, = ir.constraints
        forged = ir.model_copy(update={"constraints": (constraint.model_copy(update={"tolerance": .9}),)})
        self.assertEqual(compile_ir(forged).issues[0].code, "ir.noncanonical")
        with TestClient(app) as client, patch("app.api_support.render_manager.create") as queue:
            for fields, code, target_field in [
                ({"tolerance": 0.124, "allow_inconclusive": True}, "math.disproved", "expected"),
                ({"time": 1.001}, "math.error", "time"),
            ]:
                request.graph.nodes[1].parameters.update(fields)
                payload = request.model_dump(by_alias=True)
                check = client.post("/api/graphs/validate", json=payload).json()
                self.assertFalse(check["valid"])
                self.assertEqual(check["issues"][0]["code"], code)
                self.assertIn(target_field, check["issues"][0]["parameters"])
                self.assertFalse(check["mathFindings"][0]["override"])
                rejected = client.post("/api/renders", json=payload)
                self.assertEqual(rejected.status_code, 422)
            queue.assert_not_called()

    def test_path_using_an_unsupported_quantity_requires_an_explicit_override(self) -> None:
        request = GraphRequest.model_validate({"graph": {
            "nodes": [
                {"id": "velocity", "componentId": "physics.velocity"},
                {"id": "mass", "componentId": "physics.mass"},
                {"id": "force", "componentId": "physics.force"},
                {"id": "impulse", "componentId": "physics.impulse"},
                {"id": "updated_velocity", "componentId": "physics.impulse_to_velocity"},
                {"id": "path", "componentId": "physics.kinematic_path"},
                {"id": "check", "componentId": "control.verify_path_position"},
            ],
            "edges": [
                {"id": f"wire-{index}", "source": source, "sourceHandle": handle,
                 "target": target, "targetHandle": handle}
                for index, (source, handle, target) in enumerate([
                    ("force", "force", "impulse"), ("impulse", "impulse", "updated_velocity"),
                    ("velocity", "velocity", "updated_velocity"), ("mass", "mass", "updated_velocity"),
                    ("updated_velocity", "velocity", "path"), ("path", "trajectory", "check"),
                ])
            ],
        }})
        blocked = compile_scene(request)
        self.assertFalse(blocked.valid)
        self.assertEqual(blocked.issues[0].code, "math.unsupported")
        request.graph.nodes[-1].parameters["allow_inconclusive"] = True
        continued = compile_scene(request)
        self.assertTrue(continued.valid, continued.issues)
        finding, = continued.math_findings
        self.assertEqual((finding.status, finding.override), ("unsupported", True))

    def test_exact_rank_is_consistent_between_the_diagram_and_its_verification(self) -> None:
        scene = GraphRequest.model_validate({"graph": {
            "nodes": [
                {"id": "matrix", "componentId": "algebra.matrix_value", "parameters": {"entries": [[1,0],[0,1e-18]]}},
                {"id": "rank", "componentId": "algebra.matrix_rank"},
                {"id": "proof", "componentId": "control.verify_matrix", "parameters": {"expected": [["2"]]}},
                {"id": "show", "componentId": "animation.fade_in"},
            ], "edges": [
                {"id": "input", "source": "matrix", "sourceHandle": "matrix", "target": "rank", "targetHandle": "matrix"},
                {"id": "check", "source": "rank", "sourceHandle": "calculation", "target": "proof", "targetHandle": "calculation"},
                {"id": "display", "source": "rank", "target": "show"},
            ],
        }, "timeline": [{"nodeId": "show", "start": 0, "duration": 1}]})
        result = compile_scene(scene)
        self.assertTrue(result.valid, result.issues)
        self.assertEqual(result.math_findings[0].expression, "[[2]]")
        native = execute_construct_without_render(result.code)
        self.assertTrue(any(getattr(item, "tex_string", "").endswith("2") for item in native.mobjects))

    def test_exact_matrix_operations_follow_port_order_and_keep_fractional_results(self) -> None:
        matrix = {"matrix": {"entries": [[2,1],[0,1]]}}
        for operation, inputs, expected in [
            ("matrix_inverse", matrix, [["1/2","-1/2"],["0","1"]]),
            ("matrix_transpose", matrix, [["2","0"],["1","1"]]),
            ("matrix_determinant", matrix, [["2"]]),
            ("matrix_rank", matrix, [["2"]]),
            ("matrix_product", {"left": matrix["matrix"], "right": {"entries": [[1,0],[1,1]]}}, [["3","1"],["1","1"]]),
            ("transform_vector", {**matrix, "vector": {"coordinates": [1,2]}}, [["4"],["2"]]),
            ("solve_system", {**matrix, "rhs": {"coordinates": [4,2]}}, [["1"],["2"]]),
        ]:
            with self.subTest(operation=operation):
                result = matrix_finding("algebra_" + operation, inputs, expected)
                self.assertEqual(result.status, "verified", result)
        wrong = matrix_finding("algebra_matrix_inverse", matrix, [["0.49","-1/2"],["0","1"]])
        self.assertEqual(wrong.status, "disproved")
        self.assertIn("Row 1, column 1", wrong.counterexample)
        self.assertEqual(matrix_finding("algebra_matrix_inverse", matrix, [["1/0"]]).status, "error")

    def test_exact_symbolic_proofs_respect_domains_and_singularities(self) -> None:
        results = verify_symbolic_claims([
            claim("x**3", "3*x**2", operation="derivative"),
            claim("sqrt(x**2)", "x"),
            claim("sqrt(x**2)", "x", interval=(1, 3)),
            claim("x/x", "1"),
            claim("x/x", "1", assumption="nonzero"),
            claim("sin(x)/x", "1", operation="limit"),
            claim("3*x**2", "x**3", operation="antiderivative"),
            claim("sqrt(x**2)", "1", operation="derivative", assumption="nonnegative"),
        ])
        self.assertEqual([finding.status for finding in results],
                         ["verified", "disproved", "verified", "disproved", "verified", "verified", "verified", "unknown"])
        self.assertIn("x = -1", results[1].counterexample)
        self.assertEqual(results[3].counterexample, "x = 0")

    def test_unsupported_claims_and_worker_failure_remain_visible(self) -> None:
        results = verify_symbolic_claims([
            claim("x % 2", "0", domain="integer"),
            claim("x**2 + 2*x + 1", "(x+1)**2", domain="complex"),
            claim("1e-9999999", "0"),
            claim("sin(x)", "0", operation="limit", interval=(0, 1)),
            claim("0/(x-7)", "0"),
        ])
        self.assertEqual([item.status for item in results], ["unsupported", "verified", "unsupported", "unknown", "disproved"])
        self.assertEqual(results[-1].counterexample, "x = 7")
        with patch("app.verification.math.subprocess.run", side_effect=subprocess.TimeoutExpired("worker", 6)):
            failed, = verify_symbolic_claims([claim("x+7", "7+x")])
        self.assertEqual(failed.status, "error")

    def test_checks_of_one_scene_at_the_same_time_share_a_worker(self) -> None:
        """Opening a scene validates, evaluates and compiles it at once, and there are only two workers."""
        answers = verify_symbolic_claims([claim("x+91", "91+x")])
        output = json.dumps([answer.model_dump(mode="json", by_alias=True) for answer in answers]).encode()
        started = threading.Event()
        release = threading.Event()

        def worker(*_args, **_options):
            started.set()
            release.wait(10)
            return subprocess.CompletedProcess([], 0, stdout=output)

        with patch("app.verification.math.subprocess.run", side_effect=worker) as run, ThreadPoolExecutor(6) as pool:
            waiting = [pool.submit(verify_symbolic_claims, [claim("x+92", "92+x")]) for _ in range(6)]
            self.assertTrue(started.wait(10))
            release.set()
            self.assertEqual([item.status for job in waiting for item in job.result(20)], ["verified"] * 6)
        self.assertEqual(run.call_count, 1)

    def test_a_check_that_found_no_free_worker_does_not_blame_the_claim(self) -> None:
        slots = threading.BoundedSemaphore(1)
        slots.acquire()
        with patch("app.verification.math._WORKER_SLOTS", slots), patch("app.verification.math._SLOT_SECONDS", 0.01):
            answer, = verify_symbolic_claims([claim("x+93", "93+x")])
        self.assertEqual(answer.status, "error")
        self.assertIn("still running", answer.message)

    def test_connected_function_controls_proof_ir_and_patch_acceptance(self) -> None:
        base = derivative_scene()
        result = compile_scene(base)
        self.assertTrue(result.valid, result.issues)
        proof, = result.math_findings
        self.assertEqual((proof.node_id, proof.source_node_id, proof.expression), ("derivative", "cubic", "x**3"))
        analysis = migrate_editor_scene(base.graph, base.timeline, base.scene)
        constraint, = analysis.ir.constraints
        self.assertEqual((constraint.kind, constraint.claim.expected), ("symbolic", "3*x**2"))
        self.assertEqual(result, compile_ir(AnimationSceneIR.model_validate_json(analysis.ir.canonical_bytes())))
        forged = constraint.model_copy(update={"source_node_id": "axes"})
        self.assertEqual(compile_ir(analysis.ir.model_copy(update={"constraints": (forged,)})).issues[0].code, "ir.noncanonical")

        candidate = base.model_copy(deep=True)
        curve = next(node for node in candidate.graph.nodes if node.id == "cubic")
        curve.parameters["expression"] = "x**2"
        patch_request = propose_patch(base, candidate, reason="Change the curve without updating its derivative")
        with self.assertRaises(InvalidPatch) as context:
            apply_graph_patch(PatchApplication(graph=base.graph, timeline=base.timeline, scene=base.scene, patch=patch_request))
        self.assertEqual(context.exception.issues[0].code, "math.disproved")

        next(node for node in candidate.graph.nodes if node.id == "derivative").parameters["expected"] = "2*x"
        corrected = propose_patch(base, candidate, reason="Change the curve and its derivative")
        applied = apply_graph_patch(PatchApplication(graph=base.graph, timeline=base.timeline, scene=base.scene, patch=corrected))
        self.assertEqual(applied.math_findings[0].status, "verified")

    def test_preflight_blocks_false_claim_and_allows_only_explicit_inconclusive_override(self) -> None:
        scene = derivative_scene()
        node = next(node for node in scene.graph.nodes if node.id == "derivative")
        node.parameters["expected"] = "2*x"
        node.parameters["allow_inconclusive"] = True
        with TestClient(app) as client, patch("app.api_support.render_manager.create") as queue:
            payload = scene.model_dump(by_alias=True)
            rejected = client.post("/api/renders", json=payload)
            checked = client.post("/api/graphs/validate", json=payload)
        self.assertEqual(rejected.status_code, 422)
        self.assertEqual(rejected.json()["detail"][0]["code"], "math.disproved")
        self.assertEqual(checked.json()["mathFindings"][0]["status"], "disproved")
        self.assertFalse(checked.json()["mathFindings"][0]["override"])
        queue.assert_not_called()

        node.parameters["expected"] = "x%2"
        continued = compile_scene(scene)
        self.assertTrue(continued.valid, continued.issues)
        self.assertEqual(continued.math_findings[0].status, "unsupported")
        self.assertTrue(continued.math_findings[0].override)
        node.parameters["allow_inconclusive"] = False
        self.assertEqual(compile_scene(scene).issues[0].code, "math.unsupported")

    def test_exact_authored_geometry_and_si_quantities_follow_connected_parameters(self) -> None:
        request = GraphRequest.model_validate({"graph": {
            "nodes": [
                {"id": "point", "componentId": "geometry.dot", "parameters": {"x": 0.6, "y": 0.8}},
                {"id": "region", "componentId": "geometry.circle"},
                {"id": "placement", "componentId": "control.verify_point"},
                {"id": "force", "componentId": "physics.force", "parameters": {"x": 6, "y": -8}},
                {"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}},
                {"id": "accel", "componentId": "physics.acceleration", "parameters": {"x": 3, "y": -4}},
                {"id": "newton", "componentId": "control.verify_force"},
            ],
            "edges": [
                {"id": name, "source": source, "sourceHandle": handle, "target": target, "targetHandle": handle}
                for name, source, handle, target in [
                    ("point-check", "point", "point", "placement"), ("region-check", "region", "reference", "placement"),
                    ("force-check", "force", "force", "newton"), ("mass-check", "mass", "mass", "newton"),
                    ("accel-check", "accel", "acceleration", "newton"),
                ]
            ],
        }})
        result = compile_scene(request)
        self.assertTrue(result.valid, result.issues)
        self.assertEqual([(item.property, item.status) for item in result.math_findings],
                         [("newtons_second_law", "verified"), ("point_in_circle", "verified")])
        request.graph.nodes[0].parameters["y"] = 0.81
        request.graph.nodes[4].parameters["mass"] = 2.01
        result = compile_scene(request)
        self.assertEqual([item.status for item in result.math_findings], ["disproved", "disproved"])
        self.assertFalse(result.valid)

        region = request.graph.nodes[1]
        region.component_id = "geometry.line"
        region.parameters = {"start": [0, 0], "end": [0.6, 0.8]}
        request.graph.nodes[4].parameters["mass"] = 2
        request.graph.nodes[0].parameters = {"x": 0.3, "y": 0.4}
        on_segment = compile_scene(request)
        self.assertTrue(on_segment.valid, on_segment.issues)
        self.assertEqual(on_segment.math_findings[1].property, "point_on_segment")
        request.graph.nodes[0].parameters = {"x": 0.9, "y": 1.2}
        self.assertEqual(compile_scene(request).math_findings[1].status, "disproved")
