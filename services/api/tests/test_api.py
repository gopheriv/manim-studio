from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app.artifact_storage import S3ArtifactStore
from app.db import dispose_engines, session_scope
from app.main import app
from app.main import render_manager as api_render_manager
from app.models import RenderJobRecord
from app.registry import COMPONENT_BY_ID, COMPONENTS
from app.rendering import RenderManager
from app.retrieval.knowledge import KnowledgeIndex, knowledge_index
from app.retrieval.upstream_docs import UpstreamDocsLoadResult
from app.schemas import GeneratedGraphAddition, NodeExplanationContent, NodeGraph, ProjectAsset, ProjectDocument, RepairEdits, SceneConfig
from app.storage import save_project


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(dispose_engines)
        self.addCleanup(api_render_manager.shutdown, wait=True)
        self.previous_data_dir = os.environ.get("MANIM_STUDIO_DATA_DIR")
        os.environ["MANIM_STUDIO_DATA_DIR"] = self.temp_dir.name
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def tearDown(self) -> None:
        if self.previous_data_dir is None:
            os.environ.pop("MANIM_STUDIO_DATA_DIR", None)
        else:
            os.environ["MANIM_STUDIO_DATA_DIR"] = self.previous_data_dir

    def test_health_and_component_registry(self) -> None:
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["databaseReady"])
        self.assertEqual(health.json()["components"], len(COMPONENTS))
        self.assertGreater(health.json()["knowledgeRecords"], 40)
        definitions = self.client.get("/api/components")
        self.assertEqual(definitions.status_code, 200)
        self.assertEqual(len(definitions.json()), len(COMPONENTS))

    def test_bundled_examples_are_available_as_projects(self) -> None:
        response = self.client.get("/api/examples")
        self.assertEqual(response.status_code, 200, response.text)
        examples = response.json()
        self.assertLessEqual({
            "Geometry · Circle transformation",
            "Algebra · Shift a parabola",
            "Physics · Projectile motion",
            "Algebra · Match equation terms",
            "Calculus · A moving secant",
            "Linear Algebra · Shear a grid and its basis",
            "Statistics · Bin observations",
        }, {example["name"] for example in examples})
        self.assertTrue(all(example["graph"]["nodes"] for example in examples))

    def test_health_reports_local_ollama_when_model_is_configured(self) -> None:
        with patch.dict(os.environ, {
            "MANIM_STUDIO_LLM_PROVIDER": "ollama",
            "MANIM_STUDIO_LLM_MODEL": "llama3.1:8b",
            "OPENAI_API_KEY": "",
        }):
            health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.json()["llmConfigured"])

    def test_knowledge_reindex_reloads_attributed_sources(self) -> None:
        response = self.client.post("/api/ai/reindex")
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.json()["records"], response.json()["components"])
        self.assertGreaterEqual(response.json()["sources"], 4)

    def test_knowledge_reindex_can_explicitly_ingest_and_cache_upstream_docs(self) -> None:
        self.addCleanup(knowledge_index.reload)
        result = UpstreamDocsLoadResult(
            version="0.21.0",
            records=[{
                "id": "manim-manual:api-test:0",
                "kind": "api_class",
                "title": "Circle",
                "text": "Circle is a configurable mathematical shape.",
                "component_ids": ("geometry.circle",),
                "tags": ("manim", "circle"),
                "source_title": "ManimCE Reference Manual 0.21.0: Circle",
                "source_url": "https://docs.manim.community/en/v0.21.0/reference/Circle.html",
                "source_version": "0.21.0",
                "retrieved_at": "2026-11-09",
                "supported_manim_versions": ("0.21.0",),
            }],
            pages_discovered=12,
            pages_fetched=10,
            pages_failed=1,
            pages_skipped=1,
        )
        with patch("app.routers.ai.load_upstream_api_records", return_value=result), \
                patch("app.retrieval.knowledge.installed_manim_version", return_value="0.21.0"), \
                patch.dict(os.environ, {"OPENAI_API_KEY": "", "MANIM_STUDIO_QDRANT_URL": ""}):
            response = self.client.post("/api/ai/reindex", json={"includeUpstream": True, "maxPages": 10})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["upstreamVersion"], "0.21.0")
        self.assertEqual(response.json()["upstreamPagesDiscovered"], 12)
        self.assertEqual(response.json()["upstreamPagesFetched"], 10)
        self.assertEqual(response.json()["upstreamPagesFailed"], 1)
        self.assertEqual(response.json()["upstreamPagesSkipped"], 1)
        self.assertTrue(any(record.id.startswith("manim-manual:") for record in knowledge_index.records))

    def test_search_returns_existing_physics_components(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "MANIM_STUDIO_QDRANT_URL": ""}):
            response = self.client.post("/api/ai/search-components", json={"query": "body accelerating under gravity"})
        self.assertEqual(response.status_code, 200)
        ids = [result["component"]["id"] for result in response.json()]
        self.assertIn("physics.projectile_path", ids)
        self.assertIn("animation.move_along_path", ids)
        self.assertTrue(all(result["retrievalMode"] == "bm25" for result in response.json()))

    def test_unknown_qualified_component_requests_do_not_call_the_generator(self) -> None:
        with patch("app.routers.ai.configured_provider") as provider:
            for name in ("animation.bezier_flock", "geometry.кватернионный_фрактал"):
                with self.subTest(name=name):
                    search = self.client.post("/api/ai/search-components", json={"query": name})
                    generation = self.client.post("/api/ai/generate-graph", json={"prompt": name})
                    self.assertEqual(search.json(), [])
                    self.assertEqual(generation.status_code, 422, generation.text)
        provider.assert_not_called()

    def test_saved_graph_components_are_validated_persisted_retrieved_and_deleted(self) -> None:
        self.addCleanup(knowledge_index.reload)
        body = {
            "name": "Helix badge",
            "description": "Reusable circle reveal composition for orbital icon demonstrations.",
            "tags": ["orbital", "badge"],
            "graph": {
                "nodes": [
                    {"id": "shape", "componentId": "geometry.circle", "parameters": {"radius": 1.5}},
                    {"id": "reveal", "componentId": "animation.create"},
                ],
                "edges": [{"id": "shape-reveal", "source": "shape", "target": "reveal"}],
            },
            "timeline": [{"nodeId": "reveal", "start": 0, "duration": 1.2}],
        }
        created = self.client.post("/api/library/components", json=body)
        self.assertEqual(created.status_code, 201, created.text)
        saved = created.json()
        self.assertEqual(saved["schemaVersion"], "1.0.0")
        self.assertEqual(saved["componentIds"], ["geometry.circle", "animation.create"])
        self.assertEqual(saved["graph"]["nodes"][0]["parameters"]["radius"], 1.5)

        listing = self.client.get("/api/library/components")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()[0]["id"], saved["id"])
        self.assertNotIn("graph", listing.json()[0])
        detail = self.client.get(f"/api/library/components/{saved['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["timeline"][0]["duration"], 1.2)
        compiled = self.client.post("/api/graphs/compile", json={
            "graph": detail.json()["graph"],
            "timeline": detail.json()["timeline"],
        })
        self.assertEqual(compiled.status_code, 200, compiled.text)
        self.assertTrue(compiled.json()["valid"], compiled.json()["issues"])
        self.assertIn("Create(", compiled.json()["code"])

        search_result = self.client.post("/api/ai/search-components", json={
            "query": "orbital helix badge reusable circle reveal",
            "limit": 12,
        })
        self.assertEqual(search_result.status_code, 200, search_result.text)
        circle = next(item for item in search_result.json() if item["component"]["id"] == "geometry.circle")
        evidence = next(item for item in circle["evidence"] if item["recordId"] == f"saved-component:{saved['id']}")
        self.assertEqual(evidence["kind"], "user_component")
        self.assertEqual(evidence["title"], "Helix badge")
        self.assertTrue(evidence["sourceUrl"].endswith(saved["id"]))

        deleted = self.client.delete(f"/api/library/components/{saved['id']}")
        self.assertEqual(deleted.status_code, 204)
        self.assertEqual(self.client.get(f"/api/library/components/{saved['id']}").status_code, 404)
        after_delete = self.client.post("/api/ai/search-components", json={
            "query": "orbital helix badge reusable circle reveal",
            "limit": 12,
        })
        self.assertFalse(any(
            item["recordId"] == f"saved-component:{saved['id']}"
            for result in after_delete.json() for item in result["evidence"]
        ))

    def test_invalid_graph_cannot_be_saved_as_a_reusable_component(self) -> None:
        response = self.client.post("/api/library/components", json={
            "name": "Broken graph",
            "description": "An animation without its required object input.",
            "graph": {"nodes": [{"id": "reveal", "componentId": "animation.create"}], "edges": []},
            "timeline": [{"nodeId": "reveal", "start": 0, "duration": 1}],
        })
        self.assertEqual(response.status_code, 422)
        self.assertIn("port.required", {issue["code"] for issue in response.json()["detail"]})
        self.assertEqual(self.client.get("/api/library/components").json(), [])

    def test_suggest_animation_returns_only_registered_animation_blocks(self) -> None:
        response = self.client.post("/api/ai/suggest-animation", json={
            "prompt": "move a dot along a path",
            "limit": 5,
        })
        self.assertEqual(response.status_code, 200, response.text)
        suggestions = response.json()["suggestions"]
        self.assertTrue(suggestions)
        self.assertTrue(all(item["component"]["executionBehavior"] == "animation" for item in suggestions))
        self.assertTrue(all(item["component"]["id"] in COMPONENT_BY_ID for item in suggestions))

    def test_suggest_animation_includes_camera_actions(self) -> None:
        response = self.client.post("/api/ai/suggest-animation", json={
            "prompt": "move the 3D camera around a solid",
            "limit": 6,
        })
        self.assertEqual(response.status_code, 200, response.text)
        actions = {entry["component"]["id"] for entry in response.json()["suggestions"]}
        self.assertIn("camera.move", actions)

    def test_explain_node_validates_parameters_and_returns_grounded_evidence(self) -> None:
        class FakeProvider:
            def explain_node(self, component, parameters, question, evidence):
                assert component["id"] == "geometry.circle"
                assert parameters["radius"] == 2.0
                assert question == "What does radius control?"
                assert evidence
                return NodeExplanationContent.model_validate({
                    "explanation": "The block creates a circular Mobject.",
                    "parameterNotes": [{"parameter": "radius", "note": "Sets the circle radius in scene units."}],
                    "caveats": [],
                })

        with patch("app.routers.ai.configured_provider", return_value=FakeProvider()):
            response = self.client.post("/api/ai/explain-node", json={
                "componentId": "geometry.circle",
                "parameters": {"radius": 2},
                "question": "What does radius control?",
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["parameterNotes"][0]["parameter"], "radius")
        self.assertTrue(response.json()["evidence"])

        invalid = self.client.post("/api/ai/explain-node", json={
            "componentId": "geometry.circle", "parameters": {"radius": -1},
        })
        self.assertEqual(invalid.status_code, 422)

    def test_compile_endpoint_applies_scene_chain_settings(self) -> None:
        response = self.client.post("/api/graphs/compile", json={
            "graph": {
                "nodes": [
                    {"id": "scene", "componentId": "scene.create"},
                    {"id": "background", "componentId": "scene.set_background", "parameters": {"background": "#203040"}},
                    {"id": "fps", "componentId": "scene.set_frame_rate", "parameters": {"frame_rate": 24}},
                    {"id": "circle", "componentId": "geometry.circle"},
                    {"id": "draw", "componentId": "animation.create"},
                ],
                "edges": [
                    {"id": "scene-background", "source": "scene", "target": "background", "sourceHandle": "scene", "targetHandle": "scene"},
                    {"id": "background-fps", "source": "background", "target": "fps", "sourceHandle": "scene", "targetHandle": "scene"},
                    {"id": "circle-draw", "source": "circle", "target": "draw"},
                ],
            },
            "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
            "scene": {"frameRate": 30, "frameWidth": 14.222, "frameHeight": 8},
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("config.frame_rate = 24", response.json()["code"])
        self.assertIn("ManimColor('#203040')", response.json()["code"])

    def test_preview_frame_returns_compiled_playhead_image_and_timing(self) -> None:
        with patch("app.api_support.render_manager.preview_frame", return_value=(b"\x89PNG\r\n\x1a\nframe", 1234)) as preview:
            response = self.client.post("/api/graphs/preview-frame", json={
                "graph": {
                    "nodes": [
                        {"id": "circle", "componentId": "geometry.circle"},
                        {"id": "draw", "componentId": "animation.create"},
                    ],
                    "edges": [{"id": "circle-draw", "source": "circle", "target": "draw"}],
                },
                "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
                "time": 0.5,
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertEqual(response.headers["x-preview-duration-ms"], "1234")
        self.assertEqual(response.content, b"\x89PNG\r\n\x1a\nframe")
        self.assertEqual(preview.call_args.args[1], 0.5)
        self.assertIn("Create(", preview.call_args.args[0])

    def test_preview_frame_rejects_invalid_graph_before_rendering(self) -> None:
        with patch("app.api_support.render_manager.preview_frame") as preview:
            response = self.client.post("/api/graphs/preview-frame", json={
                "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": -1}}]},
                "timeline": [],
                "time": 0,
            })
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"][0]["nodeId"], "circle")
        preview.assert_not_called()

    def test_graph_generation_reports_missing_provider_configuration(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "MANIM_STUDIO_LLM_MODEL": ""}):
            response = self.client.post("/api/ai/generate-graph", json={"prompt": "draw and animate a circle"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("OPENAI_API_KEY", response.json()["detail"])

    def test_canonical_ir_export_compiles_the_same_source_as_editor_request(self) -> None:
        request = {
            "graph": {
                "nodes": [{"id": "shape", "componentId": "geometry.circle"},
                          {"id": "draw", "componentId": "animation.create"}],
                "edges": [{"id": "draw-shape", "source": "shape", "target": "draw"}],
            },
            "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
        }
        migration = self.client.post("/api/graphs/ir", json=request)
        self.assertEqual(migration.status_code, 200, migration.text)
        payload = migration.json()
        self.assertEqual(payload["ir"]["schema_version"], "m2m.ir.v1")
        self.assertEqual(payload["digest"], self.client.post("/api/graphs/ir", json=request).json()["digest"])
        compiled = self.client.post("/api/ir/compile", json=payload["ir"])
        self.assertEqual(compiled.status_code, 200, compiled.text)
        self.assertTrue(compiled.json()["valid"])
        self.assertEqual(compiled.json(), self.client.post("/api/graphs/compile", json=request).json())

    def test_ai_proposal_requires_apply_and_rejects_a_stale_or_wrong_scene(self) -> None:
        class CircleProvider:
            def generate(self, prompt, candidates, graph, timeline, evidence):
                return GeneratedGraphAddition.model_validate({
                    "nodes": [{"id": "new-circle", "componentId": "geometry.circle", "parameters": []},
                              {"id": "reveal", "componentId": "animation.create", "parameters": []}],
                    "edges": [{"source": "new-circle", "target": "reveal", "sourceHandle": "object", "targetHandle": "object"}],
                    "timeline": [{"nodeId": "reveal", "start": 0, "duration": 1}],
                    "summary": "Draw a circle.",
                })

        base = {"graph": {"nodes": [], "edges": []}, "timeline": [], "projectId": "project-a", "sceneId": "scene-a"}
        with patch("app.routers.ai.configured_provider", return_value=CircleProvider()):
            proposed = self.client.post("/api/ai/proposals", json={**base, "mode": "generate", "prompt": "Draw and animate a circle"})
        self.assertEqual(proposed.status_code, 200, proposed.text)
        preview = proposed.json()
        self.assertEqual([op["op"] for op in preview["patch"]["operations"]], ["add_node", "add_node", "connect", "add_event"])
        request = {**base, "patch": preview["patch"]}
        stale = self.client.post("/api/graph-patches/apply", json={**request, "scene": {"background": "#222222"}})
        self.assertEqual(stale.status_code, 409, stale.text)
        wrong_scene = self.client.post("/api/graph-patches/apply", json={**request, "sceneId": "scene-b"})
        self.assertEqual(wrong_scene.status_code, 409, wrong_scene.text)
        applied = self.client.post("/api/graph-patches/apply", json=request)
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["ir_digest"], preview["ir_digest"])
        self.assertEqual(applied.json()["graph"], preview["graph"])

    def test_generated_nodes_that_reuse_existing_ids_are_renamed(self) -> None:
        class ReusingProvider:
            def generate(self, prompt, candidates, graph, timeline, evidence):
                return GeneratedGraphAddition.model_validate({
                    "nodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": []},
                              {"id": "draw", "componentId": "animation.create", "parameters": []}],
                    "edges": [{"source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
                    "timeline": [{"nodeId": "draw", "start": 1, "duration": 1}],
                    "summary": "Draw another circle.",
                })

        existing = {
            "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"},
                                {"id": "draw", "componentId": "animation.create"}],
                      "edges": [{"id": "e1", "source": "circle", "target": "draw"}]},
            "timeline": [{"id": "t1", "nodeId": "draw", "start": 0, "duration": 1}],
        }
        with patch("app.routers.ai.configured_provider", return_value=ReusingProvider()):
            response = self.client.post("/api/ai/generate-graph", json={**existing, "prompt": "Draw and animate a circle"})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual([node["id"] for node in payload["graph"]["nodes"]], ["circle", "draw", "circle-2", "draw-2"])
        self.assertIn(("circle-2", "draw-2"), [(edge["source"], edge["target"]) for edge in payload["graph"]["edges"]])
        self.assertEqual([event["nodeId"] for event in payload["timeline"]], ["draw", "draw-2"])

    def test_approved_saved_scene_proposals_record_revision_lineage(self) -> None:
        from app.graph_patches import propose_patch
        from app.schemas import GraphRequest

        created = self.client.post("/api/projects", json={"name": "Revision lesson", "graph": {"nodes": [
            {"id": "shape", "componentId": "geometry.circle", "parameters": {"radius": 1.0}},
        ]}})
        self.assertEqual(created.status_code, 201, created.text)
        project = created.json()
        project_id, scene_id = project["id"], project["activeSceneId"]
        url = f"/api/projects/{project_id}/scenes/{scene_id}/revisions"

        def approval(base_project, radius):
            base = GraphRequest.model_validate({key: base_project[key] for key in ("graph", "timeline", "scene")})
            candidate = base.model_copy(deep=True)
            candidate.graph.nodes[0].parameters["radius"] = radius
            patch = propose_patch(base, candidate, reason=f"Set radius to {radius}", project_id=project_id, scene_id=scene_id)
            return {"expectedUpdatedAt": base_project["updatedAt"], "patch": patch.model_dump(mode="json", by_alias=True)}

        initial_approval = approval(project, 2.0)
        first = self.client.post(url, json=initial_approval)
        self.assertEqual(first.status_code, 201, first.text)
        first = first.json()
        stale = self.client.post(url, json=initial_approval)
        self.assertEqual(stale.status_code, 409, stale.text)
        second = self.client.post(url, json=approval(first["project"], 3.0))
        self.assertEqual(second.status_code, 201, second.text)
        history = self.client.get(url).json()
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["parent_id"], history[1]["id"])
        self.assertEqual(history[0]["ir_digest"], second.json()["ir_digest"])
        self.assertEqual(history[1]["scene"]["graph"]["nodes"][0]["parameters"]["radius"], 2.0)
        reloaded = self.client.get(f"/api/projects/{project_id}").json()
        self.assertEqual(reloaded["graph"]["nodes"][0]["parameters"]["radius"], 3.0)

    def test_graph_generation_validates_and_merges_provider_additions(self) -> None:
        class FakeProvider:
            def generate(self, prompt, candidates, existing_graph, existing_timeline, retrieval_evidence):
                assert prompt == "draw and animate a circle"
                assert any(component["id"] == "geometry.circle" for component in candidates)
                assert existing_timeline == []
                assert retrieval_evidence
                return GeneratedGraphAddition.model_validate({
                    "nodes": [
                        {"id": "new-circle", "componentId": "geometry.circle", "parameters": [{"name": "radius", "value": 1.1}]},
                        {"id": "new-create", "componentId": "animation.create", "parameters": []},
                    ],
                    "edges": [{"source": "new-circle", "target": "new-create", "sourceHandle": "object", "targetHandle": "object"}],
                    "timeline": [{"nodeId": "new-create", "start": 0, "duration": 1.2}],
                    "summary": "Draw a new circle.",
                })

        with patch("app.routers.ai.configured_provider", return_value=FakeProvider()):
            response = self.client.post("/api/ai/generate-graph", json={"prompt": "draw and animate a circle"})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(len(payload["graph"]["nodes"]), 2)
        self.assertEqual(len(payload["graph"]["edges"]), 1)
        self.assertEqual(payload["timeline"][0]["nodeId"], "new-create")
        self.assertEqual(payload["summary"], "Draw a new circle.")

    def test_graph_generation_includes_typed_providers_for_a_projection_lesson(self) -> None:
        class ProjectionProvider:
            def generate(self, prompt, candidates, existing_graph, existing_timeline, retrieval_evidence):
                by_id = {component["id"]: component for component in candidates}
                assert len(by_id) <= 24
                assert "algebra.project_vector" in by_id
                assert by_id["algebra.vector_value"]["outputs"][0]["type"] == "algebra_vector"
                return GeneratedGraphAddition.model_validate({
                    "nodes": [
                        {"id": "u", "componentId": "algebra.vector_value", "parameters": [{"name": "coordinates", "value": [3, 4]}]},
                        {"id": "v", "componentId": "algebra.vector_value", "parameters": [{"name": "coordinates", "value": [2, 0]}]},
                        {"id": "project", "componentId": "algebra.project_vector", "parameters": []},
                        {"id": "show", "componentId": "animation.create", "parameters": []},
                    ],
                    "edges": [
                        {"source": "u", "target": "project", "sourceHandle": "vector", "targetHandle": "vector"},
                        {"source": "v", "target": "project", "sourceHandle": "vector", "targetHandle": "direction"},
                        {"source": "project", "target": "show", "sourceHandle": "object", "targetHandle": "object"},
                    ],
                    "timeline": [{"nodeId": "show", "start": 0, "duration": 1}],
                    "summary": "Project a vector onto a direction.",
                })

        with patch("app.routers.ai.configured_provider", return_value=ProjectionProvider()), \
                patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None):
            for prompt in ("Drop a perpendicular to resolve a vector in another direction",
                           "Изобрази проекцию вектора на заданное направление"):
                with self.subTest(prompt=prompt):
                    response = self.client.post("/api/ai/generate-graph", json={"prompt": prompt})
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(len(response.json()["graph"]["edges"]), 3)

    def test_kinematic_proposal_expands_typed_inputs_and_preserves_sent_evidence(self) -> None:
        typed_inputs = {"position": "physics.position", "velocity": "physics.velocity",
                        "acceleration": "physics.acceleration"}
        addition = GeneratedGraphAddition.model_validate({
            "nodes": [
                {"id": handle, "componentId": component} for handle, component in typed_inputs.items()
            ] + [
                {"id": "path", "componentId": "physics.kinematic_path"},
                {"id": "dot", "componentId": "geometry.dot"},
                {"id": "motion", "componentId": "animation.move_along_path"},
            ],
            "edges": [
                {"source": handle, "sourceHandle": handle, "target": "path", "targetHandle": handle}
                for handle in typed_inputs
            ] + [
                {"source": "dot", "sourceHandle": "object", "target": "motion", "targetHandle": "object"},
                {"source": "path", "sourceHandle": "object", "target": "motion", "targetHandle": "path"},
            ],
            "timeline": [{"nodeId": "motion", "start": 0, "duration": 2}],
            "summary": "Animate a dot with typed initial conditions.",
        })
        provider = Mock()
        provider.generate.return_value = addition
        with patch("app.routers.ai.knowledge_index", KnowledgeIndex([])), \
                patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None), \
                patch("app.routers.ai.configured_provider", return_value=provider):
            response = self.client.post("/api/ai/proposals", json={
                "mode": "generate", "prompt": "physics.kinematic_path", "graph": {"nodes": [], "edges": []},
                "timeline": [], "scene": {},
            })
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        _, catalog, _, _, evidence = provider.generate.call_args.args
        path = next(item for item in catalog if item["id"] == "physics.kinematic_path")
        self.assertEqual({item["portId"]: item["providers"][0]["componentId"] for item in path["dependencies"]},
                         typed_inputs)
        evidence_ids = [item["recordId"] for item in evidence]
        self.assertTrue({f"registry:{item}" for item in typed_inputs.values()}.issubset(evidence_ids))
        self.assertEqual(payload["patch"]["evidence_ids"], evidence_ids)
        self.assertEqual(len(payload["graph"]["edges"]), 5)
        self.assertEqual(payload["timeline"][0]["nodeId"], "motion")

    def test_generation_corrects_one_unknown_component_without_rewriting_the_base(self) -> None:
        provider = Mock()
        provider.generate.return_value = GeneratedGraphAddition.model_validate({
            "nodes": [{"id": "shape", "componentId": "fabricated.circle"},
                      {"id": "reveal", "componentId": "animation.create"}],
            "edges": [{"source": "shape", "target": "reveal", "sourceHandle": "object", "targetHandle": "object"}],
            "timeline": [{"nodeId": "reveal", "start": 0.5, "duration": 1}],
            "summary": "Draw a circle after the wait.",
        })
        provider.repair.return_value = RepairEdits.model_validate({
            "nodes": [{"nodeId": "shape", "componentId": "geometry.circle"}], "summary": "Use the registered Circle block.",
        })
        base_event = {"id": "base-wait", "nodeId": "wait", "start": 0, "duration": .5, "easing": "linear"}
        body = {"mode": "generate", "prompt": "Draw a circle after the existing wait.",
                "graph": {"nodes": [{"id": "wait", "componentId": "animation.wait"}], "edges": []},
                "timeline": [base_event], "scene": {}}
        with patch("app.routers.ai.configured_provider", return_value=provider):
            response = self.client.post("/api/ai/proposals", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        provider.generate.assert_called_once()
        provider.repair.assert_called_once()
        _, candidates, graph, _, issues, evidence, scope = provider.repair.call_args.args
        self.assertEqual(issues[0].node_id, "shape")
        self.assertIn("geometry.circle", scope["replacementComponents"]["shape"])
        self.assertNotIn("wait", scope["replacementComponents"])
        self.assertTrue(all(component["id"] in COMPONENT_BY_ID for component in candidates))
        self.assertLessEqual(len(candidates), 24)
        self.assertTrue(any(node.component_id == "fabricated.circle" for node in graph.nodes))
        result = response.json()
        self.assertEqual(result["timeline"][0], base_event)
        self.assertEqual([node["componentId"] for node in result["graph"]["nodes"]], ["animation.wait", "geometry.circle", "animation.create"])
        self.assertTrue({item["recordId"] for item in evidence}.issubset(result["patch"]["evidence_ids"]))
        self.assertLessEqual(len(result["patch"]["evidence_ids"]), 24)

        provider.repair.reset_mock()
        provider.repair.return_value = RepairEdits.model_validate({
            "nodes": [{"nodeId": "wait", "componentId": "animation.create"}], "summary": "Rewrite the base.",
        })
        with patch("app.routers.ai.configured_provider", return_value=provider):
            failed = self.client.post("/api/ai/proposals", json=body)
        self.assertEqual(failed.status_code, 422, failed.text)
        self.assertIn("generation.component_not_retrieved", {issue["code"] for issue in failed.json()["detail"]})
        provider.repair.assert_called_once()

    def test_graph_repair_retrieves_a_producer_for_the_diagnosed_port(self) -> None:
        provider = Mock()
        provider.repair.return_value = RepairEdits.model_validate({
            "addNodes": [{"id": "circle", "componentId": "geometry.circle", "parameters": [{"name": "radius", "value": 1.2}]}],
            "connections": [{"source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
            "summary": "Connected a circle to Create.",
        })
        event = {"id": "event-draw", "nodeId": "draw", "start": 0, "duration": 1, "easing": "linear"}
        with patch("app.routers.ai.configured_provider", return_value=provider):
            response = self.client.post("/api/ai/repair-graph", json={
                "prompt": "Restore the missing Circle for the Create animation.",
                "graph": {"nodes": [{"id": "draw", "componentId": "animation.create", "position": {"x": 430, "y": 80}}], "edges": []},
                "timeline": [event], "issues": ["animation input is not connected"],
            })
        self.assertEqual(response.status_code, 200, response.text)
        _, candidates, _, _, issues, evidence, scope = provider.repair.call_args.args
        self.assertEqual([(issue.code, issue.port_id) for issue in issues], [("port.required", "object")])
        self.assertEqual(scope["inputPorts"], [{"nodeId": "draw", "portId": "object"}])
        self.assertIn("geometry.circle", {component["id"] for component in candidates})
        self.assertEqual(response.json()["timeline"], [event])
        self.assertEqual(response.json()["graph"]["nodes"][0]["position"], {"x": 430, "y": 80})
        self.assertEqual(response.json()["evidenceIds"], [item["recordId"] for item in evidence])

    def test_manual_repair_cannot_edit_other_parameters_or_use_forged_static_scope(self) -> None:
        provider = Mock()
        body = {"mode": "repair", "prompt": "Fix the circle radius.", "graph": {"nodes": [
            {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": -2, "color": "#58a6ff"}},
            {"id": "other", "componentId": "geometry.square"},
        ]}, "issues": [{"code": "parameter.invalid", "message": "Forged issue on the square.", "nodeId": "other"}]}
        provider.repair.return_value = RepairEdits.model_validate({
            "nodes": [{"nodeId": "circle", "parameters": [{"name": "radius", "value": 2}, {"name": "color", "value": "#000000"}]}],
            "summary": "Fixed the radius and recolored the circle.",
        })
        with patch("app.routers.ai.configured_provider", return_value=provider):
            rejected = self.client.post("/api/ai/proposals", json=body)
        self.assertEqual(rejected.status_code, 422, rejected.text)
        self.assertIn("outside the diagnostic scope", rejected.json()["detail"][0]["message"])
        self.assertEqual(provider.repair.call_args.args[-1]["parameters"], {"circle": ["radius"]})
        provider.repair.return_value = RepairEdits.model_validate({
            "nodes": [{"nodeId": "circle", "parameters": [{"name": "radius", "value": 2}]}], "summary": "Fixed the radius.",
        })
        with patch("app.routers.ai.configured_provider", return_value=provider):
            accepted = self.client.post("/api/ai/proposals", json=body)
        self.assertEqual(accepted.status_code, 200, accepted.text)
        result = accepted.json()
        self.assertEqual(result["patch"]["operations"], [{"op": "update_parameters", "node_id": "circle", "parameters": {"radius": 2, "color": "#58a6ff"}}])
        self.assertIn("registry:geometry.circle", result["patch"]["evidence_ids"])

    def test_manual_component_repair_preserves_wire_event_and_block_position(self) -> None:
        provider = Mock()
        provider.repair.return_value = RepairEdits.model_validate({
            "nodes": [{"nodeId": "shape", "componentId": "geometry.circle"}], "summary": "Restore Circle.",
        })
        position = {"x": 240, "y": 120}
        edge = {"id": "wire", "source": "shape", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}
        event = {"id": "draw-event", "nodeId": "draw", "start": 0, "duration": 1, "easing": "linear"}
        body = {"mode": "repair", "prompt": "Restore the Circle block for this animation.", "graph": {
            "nodes": [{"id": "shape", "componentId": "fabricated.circle", "position": position},
                      {"id": "draw", "componentId": "animation.create"}], "edges": [edge],
        }, "timeline": [event]}
        with patch("app.routers.ai.configured_provider", return_value=provider):
            response = self.client.post("/api/ai/proposals", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual([item["op"] for item in result["patch"]["operations"]], ["replace_node"])
        self.assertEqual(result["graph"]["nodes"][0]["position"], position)
        self.assertEqual(result["graph"]["edges"], [edge])
        self.assertEqual(result["timeline"], [event])

    def test_repair_retrieves_the_verified_physics_fix_and_preserves_timing(self) -> None:
        path = Path(__file__).resolve().parents[3] / "examples" / "physics_projectile.json"
        example = json.loads(path.read_text(encoding="utf-8"))
        event = example["timeline"][1]
        event["easing"] = "smooth"
        provider = Mock()
        with patch("app.routers.ai.configured_provider", return_value=provider):
            provider.repair.return_value = RepairEdits.model_validate({
                "events": [{"eventId": event["id"], "nodeId": event["nodeId"], "start": event["start"], "duration": 1, "easing": "linear"}],
                "summary": "Set linear easing and shorten the event.",
            })
            body = {"mode": "repair", "prompt": "Use physical time for the projectile.",
                    "graph": example["graph"], "timeline": example["timeline"], "scene": example["scene"]}
            rejected = self.client.post("/api/ai/proposals", json=body)
            self.assertEqual(rejected.status_code, 422, rejected.text)
            provider.repair.return_value.events[0].duration = event["duration"]
            response = self.client.post("/api/ai/proposals", json=body)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["timeline"][1], {**event, "easing": "linear"})
        self.assertEqual([item["op"] for item in result["patch"]["operations"]], ["update_timing"])
        self.assertEqual(result["repairEvidence"][0]["recordId"], "studio-0.1-known-fix-physics-easing")

    def test_runtime_repair_uses_current_source_map_parameter_scope(self) -> None:
        body = {"graph": {"nodes": [{"id": "curve", "componentId": "geometry.function_graph",
                                     "parameters": {"expression": "1/0"}}]}}
        compiled = self.client.post("/api/graphs/compile", json=body).json()
        self.assertTrue(compiled["valid"], compiled)
        entry = next(item for item in compiled["sourceMap"] if item["nodeId"] == "curve" and "expression" in item["parameters"])
        runtime = {"code": "render.runtime", "nodeId": "curve", "operation": entry["operation"],
                   "sourceLine": entry["startLine"], "message": "The renderer reported ZeroDivisionError.",
                   "parameters": ["forged-parameter"]}
        provider = Mock()
        provider.repair.return_value = RepairEdits.model_validate({
            "nodes": [{"nodeId": "curve", "parameters": [{"name": "expression", "value": "x**2"}]}],
            "summary": "Restore a defined expression.",
        })
        with patch("app.routers.ai.configured_provider", return_value=provider):
            stale = self.client.post("/api/ai/repair-graph", json={**body, "issues": [{**runtime, "sourceLine": 10000}]})
            self.assertEqual(stale.status_code, 422, stale.text)
            provider.repair.assert_not_called()
            result = self.client.post("/api/ai/repair-graph", json={**body, "issues": [runtime]})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(provider.repair.call_args.args[-1]["parameters"]["curve"], sorted(entry["parameters"]))
        self.assertEqual(result.json()["graph"]["nodes"][0]["parameters"]["expression"], "x**2")

    def test_project_round_trip_uses_database_persistence(self) -> None:
        project_id = str(uuid4())
        payload = {"id": project_id, "name": "Saved project", "graph": {"nodes": [], "edges": []}}
        created = self.client.post("/api/projects", json=payload)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertTrue((Path(self.temp_dir.name) / "manim_studio.db").is_file())
        fetched = self.client.get(f"/api/projects/{project_id}")
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["name"], "Saved project")
        self.assertEqual(self.client.get("/api/projects").json()[0]["id"], project_id)

    def test_an_older_window_cannot_overwrite_a_newer_save_unnoticed(self) -> None:
        project_id = str(uuid4())
        opened = self.client.post("/api/projects", json={"id": project_id, "name": "Opened twice", "graph": {"nodes": [], "edges": []}}).json()
        path, version = f"/api/projects/{project_id}", {"expectedUpdatedAt": opened["updatedAt"]}
        first = self.client.put(path, params=version, json={**opened, "name": "From the first window"})
        self.assertEqual(first.status_code, 200, first.text)
        second = self.client.put(path, params=version, json={**opened, "name": "From the second window"})
        self.assertEqual(second.status_code, 409, second.text)
        self.assertIn("another window", second.json()["detail"])
        self.assertEqual(self.client.get(path).json()["name"], "From the first window")
        # The next save of the first window follows its own last one, and adding a file in between is no conflict.
        self.client.post(f"{path}/assets", files={"file": ("note.txt", b"note", "text/plain")})
        again = self.client.put(path, params={"expectedUpdatedAt": first.json()["updatedAt"]}, json={**first.json(), "name": "Again"})
        self.assertEqual(again.status_code, 200, again.text)
        # Without a version the save is meant to overwrite.
        self.assertEqual(self.client.put(path, json={**opened, "name": "On purpose"}).status_code, 200)

    def test_other_websites_cannot_write_to_a_local_studio(self) -> None:
        payload = {"id": str(uuid4()), "name": "Mine", "graph": {"nodes": [], "edges": []}}
        project = f"/api/projects/{self.client.post('/api/projects', json=payload).json()['id']}"
        file = {"file": ("note.txt", b"note", "text/plain")}
        foreign = {"Origin": "https://example.org", "Sec-Fetch-Site": "cross-site"}
        self.assertEqual(self.client.post(f"{project}/assets", files=file, headers=foreign).status_code, 403)
        self.assertEqual(self.client.get(project).json()["assets"], [])
        for allowed in ({}, {"Sec-Fetch-Site": "same-origin"}, {"Sec-Fetch-Site": "same-site", "Origin": "http://localhost:5173"},
                        {"Sec-Fetch-Site": "cross-site", "Origin": "http://localhost:5173"}):
            self.assertEqual(self.client.post(f"{project}/assets", files=file, headers=allowed).status_code, 201, allowed)

    def test_project_scenes_are_crud_persisted_and_keep_one_active_scene(self) -> None:
        project_id = str(uuid4())
        created = self.client.post("/api/projects", json={
            "id": project_id, "name": "Multi scene project", "graph": {"nodes": [], "edges": []},
        })
        self.assertEqual(created.status_code, 201, created.text)
        initial = created.json()
        self.assertEqual(len(initial["scenes"]), 1)
        first_scene_id = initial["scenes"][0]["id"]
        self.assertEqual(initial["activeSceneId"], first_scene_id)

        added = self.client.post(f"/api/projects/{project_id}/scenes", json={"name": "Projectile"})
        self.assertEqual(added.status_code, 201, added.text)
        second_scene_id = added.json()["id"]
        self.assertEqual(added.json()["name"], "Projectile")
        listed = self.client.get(f"/api/projects/{project_id}/scenes")
        self.assertEqual([scene["id"] for scene in listed.json()], [first_scene_id, second_scene_id])
        self.assertEqual(self.client.get(f"/api/projects/{project_id}").json()["activeSceneId"], second_scene_id)

        updated_body = {**added.json(), "name": "Projectile motion"}
        updated = self.client.put(f"/api/projects/{project_id}/scenes/{second_scene_id}", json=updated_body)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["name"], "Projectile motion")
        self.assertEqual(self.client.get(f"/api/projects/{project_id}/scenes/{second_scene_id}").json()["name"], "Projectile motion")

        removed = self.client.delete(f"/api/projects/{project_id}/scenes/{second_scene_id}")
        self.assertEqual(removed.status_code, 204)
        reopened = self.client.get(f"/api/projects/{project_id}").json()
        self.assertEqual(reopened["activeSceneId"], first_scene_id)
        self.assertEqual(len(reopened["scenes"]), 1)
        cannot_remove_last = self.client.delete(f"/api/projects/{project_id}/scenes/{first_scene_id}")
        self.assertEqual(cannot_remove_last.status_code, 409)

    def test_oversized_asset_upload_reports_a_readable_limit(self) -> None:
        project_id = str(uuid4())
        created = self.client.post("/api/projects", json={
            "id": project_id, "name": "Asset limit", "graph": {"nodes": [], "edges": []},
        })
        self.assertEqual(created.status_code, 201, created.text)
        with patch.dict(os.environ, {"MANIM_STUDIO_MAX_ASSET_BYTES": str(1024 * 1024)}):
            uploaded = self.client.post(
                f"/api/projects/{project_id}/assets",
                files={"file": ("large.bin", b"x" * (1024 * 1024 + 1), "application/octet-stream")},
            )
        self.assertEqual(uploaded.status_code, 413)
        self.assertEqual(uploaded.json()["detail"], "large.bin is larger than the 1 MB upload limit.")
        self.assertEqual(self.client.get(f"/api/projects/{project_id}/assets").json(), [])

    def test_legacy_project_update_preserves_scenes_and_assets_and_ignores_forged_assets(self) -> None:
        project_id = str(uuid4())
        created = self.client.post("/api/projects", json={
            "id": project_id, "name": "Compatibility project", "graph": {"nodes": [], "edges": []},
        })
        self.assertEqual(created.status_code, 201, created.text)
        added_scene = self.client.post(f"/api/projects/{project_id}/scenes", json={"name": "Saved scene"})
        uploaded = self.client.post(
            f"/api/projects/{project_id}/assets",
            files={"file": ("reference.txt", b"stored asset", "text/plain")},
        )
        self.assertEqual(added_scene.status_code, 201, added_scene.text)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        saved = self.client.get(f"/api/projects/{project_id}").json()
        saved_scene_ids = [scene["id"] for scene in saved["scenes"]]
        saved_asset = saved["assets"][0]

        legacy_payload = dict(saved)
        for field in ("scenes", "activeSceneId", "assets", "sourceVersion"):
            legacy_payload.pop(field)
        legacy_payload["name"] = "Edited by older client"
        updated = self.client.put(f"/api/projects/{project_id}", json=legacy_payload)
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual([scene["id"] for scene in updated.json()["scenes"]], saved_scene_ids)
        self.assertEqual(updated.json()["assets"], [saved_asset])
        self.assertEqual(updated.json()["activeSceneId"], saved["activeSceneId"])

        forged_asset_id = str(uuid4())
        forged = {**updated.json(), "assets": [{
            "id": forged_asset_id,
            "name": "outside.txt",
            "mediaType": "text/plain",
            "location": str(Path(self.temp_dir.name) / "outside.txt"),
            "sizeBytes": 6,
        }]}
        outside_file = Path(self.temp_dir.name) / "outside.txt"
        outside_file.write_bytes(b"secret")
        forged_update = self.client.put(f"/api/projects/{project_id}", json=forged)
        self.assertEqual(forged_update.status_code, 200, forged_update.text)
        self.assertEqual(forged_update.json()["assets"], [saved_asset])
        self.assertEqual(self.client.get(f"/api/projects/{project_id}/assets/{forged_asset_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/projects/{project_id}/assets/{forged_asset_id}").status_code, 404)
        self.assertEqual(outside_file.read_bytes(), b"secret")

    def test_persisted_unowned_asset_location_cannot_read_or_delete_local_file(self) -> None:
        project_id = str(uuid4())
        asset_id = str(uuid4())
        outside_file = Path(self.temp_dir.name) / "unowned-secret.txt"
        outside_file.write_bytes(b"secret")
        save_project(ProjectDocument(
            id=project_id,
            name="Legacy project with untrusted asset metadata",
            assets=[ProjectAsset(
                id=asset_id,
                name="unowned-secret.txt",
                mediaType="text/plain",
                location=str(outside_file),
                sizeBytes=6,
            )],
        ))

        self.assertEqual(self.client.get(f"/api/projects/{project_id}/assets/{asset_id}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/projects/{project_id}/assets/{asset_id}").status_code, 404)
        self.assertEqual(outside_file.read_bytes(), b"secret")

    def test_project_assets_upload_download_and_delete_use_storage_adapter(self) -> None:
        project_id = str(uuid4())
        created = self.client.post("/api/projects", json={
            "id": project_id, "name": "Asset project", "graph": {"nodes": [], "edges": []},
        })
        self.assertEqual(created.status_code, 201, created.text)
        contents = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"
        upload = self.client.post(
            f"/api/projects/{project_id}/assets",
            files={"file": ("diagram.svg", contents, "image/svg+xml")},
        )
        self.assertEqual(upload.status_code, 201, upload.text)
        asset = upload.json()
        self.assertEqual(asset["mediaType"], "image/svg+xml")
        self.assertEqual(asset["sizeBytes"], len(contents))
        self.assertEqual(self.client.get(f"/api/projects/{project_id}/assets").json(), [asset])

        downloaded = self.client.get(f"/api/projects/{project_id}/assets/{asset['id']}")
        self.assertEqual(downloaded.status_code, 200)
        self.assertEqual(downloaded.content, contents)
        self.assertIn("diagram.svg", downloaded.headers["content-disposition"])

        removed = self.client.delete(f"/api/projects/{project_id}/assets/{asset['id']}")
        self.assertEqual(removed.status_code, 204)
        self.assertEqual(self.client.get(f"/api/projects/{project_id}/assets").json(), [])
        self.assertEqual(self.client.get(f"/api/projects/{project_id}/assets/{asset['id']}").status_code, 404)

    def test_project_assets_upload_download_delete_work_with_s3_locations(self) -> None:
        from app.artifact_storage import S3ArtifactStore

        project_id = str(uuid4())
        created = self.client.post("/api/projects", json={
            "id": project_id, "name": "S3 asset project", "graph": {"nodes": [], "edges": []},
        })
        self.assertEqual(created.status_code, 201, created.text)
        content = b"remote image bytes"
        s3_client = Mock()
        body = io.BytesIO(content)
        s3_client.get_object.return_value = {"Body": body}
        previous_store = api_render_manager.artifact_store
        api_render_manager.artifact_store = S3ArtifactStore("studio-assets", s3_client, prefix="test")
        try:
            upload = self.client.post(
                f"/api/projects/{project_id}/assets",
                files={"file": ("figure.png", content, "image/png")},
            )
            self.assertEqual(upload.status_code, 201, upload.text)
            asset = upload.json()
            self.assertTrue(asset["location"].startswith("s3://studio-assets/test/projects/"))
            download = self.client.get(f"/api/projects/{project_id}/assets/{asset['id']}")
            self.assertEqual(download.content, content)
            self.assertEqual(download.headers["content-type"], "image/png")
            self.assertEqual(self.client.delete(f"/api/projects/{project_id}/assets/{asset['id']}").status_code, 204)
        finally:
            api_render_manager.artifact_store = previous_store
        self.assertTrue(body.closed)
        s3_client.delete_object.assert_called_once()

    def test_existing_json_projects_are_imported_without_deleting_source(self) -> None:
        project_id = str(uuid4())
        legacy_directory = Path(self.temp_dir.name) / "projects"
        legacy_directory.mkdir()
        legacy_file = legacy_directory / f"{project_id}.json"
        legacy_file.write_text('{"id":"' + project_id + '","name":"Legacy","graph":{"nodes":[],"edges":[]}}', encoding="utf-8")

        response = self.client.get("/api/projects")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()[0]["name"], "Legacy")
        self.assertTrue(legacy_file.is_file())

    def test_celery_jobs_persist_and_cancellation_is_visible_to_workers(self) -> None:
        manager = RenderManager(queue_mode="celery")
        with patch("app.celery_app.celery_app.send_task", side_effect=lambda *args, **kwargs: SimpleNamespace(id=kwargs["task_id"])) as send_task, \
             patch("app.celery_app.celery_app.control.revoke") as revoke:
            job = manager.create(NodeGraph(), [], SceneConfig(), "# generated", None)
            job_id = job.id
            send_task.assert_called_once_with("manim_studio.render_job", args=[job_id], task_id=job_id, retry=False)
            reopened = RenderManager(queue_mode="worker").get(job_id)
            self.assertEqual(reopened.status if reopened else None, "queued")
            cancelled = manager.cancel(job_id)
            self.assertEqual(cancelled.status if cancelled else None, "cancelled")
            revoke.assert_called_once_with(job_id, terminate=False)
            worker_result = RenderManager(queue_mode="worker").run_queued(job_id)
            self.assertEqual(worker_result.status if worker_result else None, "cancelled")

    def test_render_submissions_replay_after_concurrent_requests_and_manager_restart(self) -> None:
        manager = RenderManager(queue_mode="celery")
        body = {
            "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"},
                                {"id": "draw", "componentId": "animation.create"}],
                      "edges": [{"id": "target", "source": "circle", "target": "draw"}]},
            "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
            "sceneId": "circle-scene", "revision": "v1",
        }
        headers = {"Idempotency-Key": str(uuid4())}
        barrier = Barrier(2, timeout=30)
        create = manager.create

        def concurrent_create(*args, **kwargs):
            barrier.wait()
            return create(*args, **kwargs)

        with patch("app.api_support.render_manager", manager), patch.object(manager, "create", side_effect=concurrent_create), \
             patch("app.celery_app.celery_app.send_task") as send_task, ThreadPoolExecutor(max_workers=2) as executor:
            requests = [executor.submit(self.client.post, "/api/renders", json=body, headers=headers) for _ in range(2)]
            first, second = [future.result(timeout=40) for future in requests]
            self.assertEqual(first.status_code, 202, first.text)
            self.assertEqual(second.status_code, 202, second.text)
            job_id = first.json()["id"]
            self.assertEqual(second.json()["id"], job_id)
            send_task.assert_called_once_with("manim_studio.render_job", args=[job_id], task_id=job_id, retry=False)
        self.assertEqual([item.name for item in manager.root.iterdir()], [job_id])

        reopened = RenderManager(queue_mode="worker")
        reopened.cancel(job_id)  # The replay returns current status from the database.
        with patch("app.api_support.render_manager", reopened), patch("app.routers.renders.compile_analysis") as compile_scene, \
             patch("app.celery_app.celery_app.send_task") as send_task:
            replay = self.client.post("/api/renders", json=body, headers=headers)
            self.assertEqual(replay.status_code, 202, replay.text)
            self.assertEqual((replay.json()["id"], replay.json()["status"]), (job_id, "cancelled"))
            conflict = self.client.post("/api/renders", json={**body, "revision": "v2"}, headers=headers)
            self.assertEqual(conflict.status_code, 409, conflict.text)
            invalid = self.client.post("/api/renders", json=body, headers={"Idempotency-Key": "short"})
            self.assertEqual(invalid.status_code, 422, invalid.text)
            compile_scene.assert_not_called()
            send_task.assert_not_called()

    def test_celery_retries_persist_across_manager_restart_and_stop_at_the_limit(self) -> None:
        from kombu.exceptions import OperationalError

        def age_retry(job_id):
            with session_scope() as session:
                session.get(RenderJobRecord, job_id).updated_at = datetime.now(UTC) - timedelta(seconds=30)

        manager = RenderManager(queue_mode="celery")
        reopened = RenderManager(queue_mode="celery")
        with patch("app.celery_app.celery_app.send_task", side_effect=[OperationalError("unavailable"), None]) as send:
            job = manager.create(NodeGraph(), [], SceneConfig(), "# generated")
            self.assertEqual(reopened.get(job.id).status, "queued")
            self.assertIn("reconnect", reopened.get(job.id).message)
            reopened.recover_queued()
            send.assert_called_once()
            age_retry(job.id)
            reopened.recover_queued()
            reopened.recover_queued()
            self.assertEqual(send.call_count, 2)
            self.assertEqual(send.call_args_list[0], send.call_args_list[1])
        with session_scope() as session:
            record = session.get(RenderJobRecord, job.id)
            self.assertEqual(record.task_id, job.id)
            self.assertIs(record.request_data["dispatchConfirmed"], True)

        with patch.object(manager, "_dispatch_celery"):
            legacy = manager.create(NodeGraph(), [], SceneConfig(), "# generated")
        with session_scope() as session:
            # The previous API wrote the task ID before sending it to the broker.
            session.get(RenderJobRecord, legacy.id).task_id = legacy.id
        with patch("app.celery_app.celery_app.send_task") as send:
            reopened.recover_queued()
            reopened.recover_queued()
            send.assert_called_once_with("manim_studio.render_job", args=[legacy.id], task_id=legacy.id, retry=False)

        with patch("app.celery_app.celery_app.send_task", side_effect=OperationalError("unavailable")) as send:
            exhausted = manager.create(NodeGraph(), [], SceneConfig(), "# generated")
            for _ in range(6):
                age_retry(exhausted.id)
                reopened.recover_queued()
            self.assertEqual(send.call_count, 5)
            self.assertEqual(reopened.get(exhausted.id).status, "failed")

    def test_local_recovery_waits_for_native_cleanup_and_honors_the_attempt_limit(self) -> None:
        from app.render_cache import cache_lock
        from app.rendering import _EXECUTION_LOCK, _NATIVE_LOCK

        manager = RenderManager(queue_mode="local")
        self.addCleanup(manager.executor.shutdown)
        with patch.object(manager, "_submit_local"):
            job = manager.create(NodeGraph(), [], SceneConfig(), "# generated")
        with session_scope() as session:
            record = session.get(RenderJobRecord, job.id)
            record.status = "running"
            record.request_data = {**record.request_data, "renderAttempts": 2}

        for key in (_EXECUTION_LOCK, _NATIVE_LOCK):
            with cache_lock(manager.root / job.id, key, 0) as held, patch.object(manager, "_submit_local") as submit:
                self.assertTrue(held)
                manager.recover_queued()
                submit.assert_not_called()
        with patch("app.rendering.subprocess.Popen") as launch:
            manager.recover_queued()
            manager.executor.shutdown()
            manager.recover_queued()
            launch.assert_not_called()
        self.assertEqual(manager.get(job.id).status, "failed")
        self.assertIn("interrupted again", manager.get(job.id).message)

    def test_celery_recovery_republishes_an_abandoned_attempt_once(self) -> None:
        from app.render_cache import cache_lock
        from app.rendering import _DISPATCH_LOCK, _EXECUTION_LOCK, _NATIVE_LOCK

        manager = RenderManager(queue_mode="celery")
        with patch("app.celery_app.celery_app.send_task"):
            job = manager.create(NodeGraph(), [], SceneConfig(), "# generated")

        def interrupt(attempt):
            with session_scope() as session:
                record = session.get(RenderJobRecord, job.id)
                record.status = "running"
                record.request_data = {**record.request_data, "renderAttempts": attempt, "dispatchAttempts": 2}

        interrupt(1)
        for key in (_EXECUTION_LOCK, _NATIVE_LOCK, _DISPATCH_LOCK):
            with cache_lock(manager.root / job.id, key, 0) as held:
                self.assertTrue(held)
                manager.recover_queued()
                self.assertEqual(manager.get(job.id).status, "running")

        with patch("app.celery_app.celery_app.send_task") as publish:
            manager.recover_queued()
            restarted = manager.get(job.id)
            self.assertEqual((restarted.stage, restarted.attempt), ("queued", 1))
            publish.assert_not_called()
            manager.recover_queued()
            manager.recover_queued()
            publish.assert_called_once_with("manim_studio.render_job", args=[job.id], task_id=job.id, retry=False)

        interrupt(2)
        with patch("app.celery_app.celery_app.send_task") as publish:
            manager.recover_queued()
            manager.recover_queued()
            self.assertEqual(manager.get(job.id).stage, "failed")
            publish.assert_not_called()

    def test_s3_artifact_is_streamed_by_the_download_endpoint(self) -> None:
        manager = RenderManager(queue_mode="celery")
        with patch("app.celery_app.celery_app.send_task", side_effect=lambda *args, **kwargs: SimpleNamespace(id=kwargs["task_id"])):
            job = manager.create(NodeGraph(), [], SceneConfig(), "# generated", None)
        with session_scope() as session:
            record = session.get(RenderJobRecord, job.id)
            self.assertIsNotNone(record)
            record.status = "succeeded"
            record.artifact_path = f"s3://studio-artifacts/renders/{job.id}/output.mp4"

        body = io.BytesIO(b"verified-mp4-data")
        client = SimpleNamespace(get_object=lambda **kwargs: {"Body": body})
        previous_store = api_render_manager.artifact_store
        api_render_manager.artifact_store = S3ArtifactStore("studio-artifacts", client)
        try:
            response = self.client.get(f"/api/renders/{job.id}/artifacts")
        finally:
            api_render_manager.artifact_store = previous_store

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.content, b"verified-mp4-data")
        self.assertEqual(response.headers["content-type"], "video/mp4")
        self.assertIn(f"manim-studio-{job.id}.mp4", response.headers["content-disposition"])
        self.assertTrue(body.closed)

    def test_render_worker_persists_verified_output_through_s3_adapter(self) -> None:
        from app.artifact_storage import S3ArtifactStore
        from app.render_identity import RenderEnvironment, RenderIdentity, VideoVerification, content_hash

        s3_client = Mock()
        manager = RenderManager(queue_mode="celery", artifact_store=S3ArtifactStore("studio-artifacts", s3_client))
        project = self.client.post("/api/projects", json={"name": "Render provenance"}).json()
        with patch("app.celery_app.celery_app.send_task", side_effect=lambda *args, **kwargs: SimpleNamespace(id=kwargs["task_id"])):
            queued = manager.create(NodeGraph(), [], SceneConfig(), "# generated", project["id"])
        self.assertEqual(self.client.delete(f"/api/projects/{project['id']}").status_code, 204)
        rendering = Event()
        finish = Event()

        class FinishedProcess:
            returncode = 0
            stdin = None

            @staticmethod
            def poll() -> int:
                return 0

        def render_to_mp4(command, **kwargs):
            rendering.set()
            if not finish.wait(timeout=20):
                raise TimeoutError("The duplicate delivery did not return while the original held the lock.")
            media_dir = Path(command[command.index("--media_dir") + 1])
            output = media_dir / "videos" / "scene" / "480p30" / "GeneratedScene.mp4"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"\x00\x00\x00\x18ftyp" + b"0" * 1024)
            return FinishedProcess()

        environment = RenderEnvironment(fingerprint="0" * 64, engineVersion="0.21.0",
                                        dependencies={}, resources={}, cacheable=True, findings=[])
        identity = RenderIdentity(sourceHash="1" * 64, compilerVersion="fixture", renderProfile={}, environment=environment)

        def prepare(*args, **kwargs):
            current = manager.get(queued.id)
            self.assertEqual((current.status, current.stage, current.attempt), ("running", "preparing", 1))
            return identity

        def verification(path, _timeout):
            current = manager.get(queued.id)
            self.assertEqual((current.status, current.stage), ("running", "verifying"))
            self.assertIsNone(manager.artifact_location(queued.id))
            return VideoVerification(sha256=content_hash(path), sizeBytes=path.stat().st_size,
                                     codec="h264", width=854, height=480, frameRate="30/1", duration=.2)
        with patch("app.rendering.subprocess.Popen", side_effect=render_to_mp4) as launch, \
                patch("app.rendering.render_identity", side_effect=prepare), \
                patch("app.rendering.capture_environment", return_value=environment), \
                patch("app.rendering.verify_video", side_effect=verification), ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(manager.run_queued, queued.id)
            try:
                self.assertTrue(rendering.wait(timeout=10))
                duplicate = RenderManager(queue_mode="worker").run_queued(queued.id)
                self.assertEqual((duplicate.status, duplicate.stage), ("running", "running"))
            finally:
                finish.set()
            completed = result.result(timeout=15)
            launch.assert_called_once()

        self.assertEqual(completed.status if completed else None, "succeeded")
        self.assertEqual(completed.stage, "completed")
        self.assertEqual([call.args[1:] for call in s3_client.upload_file.call_args_list], [
            ("studio-artifacts", f"renders/{queued.id}/output.mp4"),
            ("studio-artifacts", f"renders/{queued.id}/manifest.json"),
        ])
        self.assertTrue(manager.manifest(queued.id).verification.decoded)
        self.assertEqual(manager.manifest(queued.id).project_id, project["id"])
        with session_scope() as session:
            record = session.get(RenderJobRecord, queued.id)
            self.assertEqual(record.artifact_path if record else None, f"s3://studio-artifacts/renders/{queued.id}/output.mp4")

    def test_renderer_process_does_not_inherit_api_credentials(self) -> None:
        with patch.dict(os.environ, {
            "OPENAI_API_KEY": "must-not-reach-renderer",
            "DATABASE_URL": "postgresql+psycopg://user:secret@db/studio",
            "MANIM_STUDIO_REDIS_URL": "redis://redis:6379/0",
            "MANIM_STUDIO_S3_SECRET_ACCESS_KEY": "must-not-reach-renderer",
            "AWS_SECRET_ACCESS_KEY": "also-must-not-reach-renderer",
            "PATH": "C:/renderer-tools",
        }):
            environment = RenderManager._renderer_environment()
        self.assertEqual(environment["PATH"], "C:/renderer-tools")
        self.assertNotIn("OPENAI_API_KEY", environment)
        self.assertNotIn("DATABASE_URL", environment)
        self.assertNotIn("MANIM_STUDIO_REDIS_URL", environment)
        self.assertNotIn("MANIM_STUDIO_S3_SECRET_ACCESS_KEY", environment)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", environment)
        self.assertEqual(environment["PYTHONUNBUFFERED"], "1")
        # Renderer output lands in render.log, which the API reads as UTF-8 on every platform.
        self.assertEqual(environment["PYTHONUTF8"], "1")
        self.assertEqual(environment["PYTHONIOENCODING"], "utf-8")

    def test_project_render_history_is_durable_and_survives_project_deletion(self) -> None:
        project_id = str(uuid4())
        response = self.client.post("/api/projects", json={
            "id": project_id, "name": "History project", "graph": {"nodes": [], "edges": []},
        })
        self.assertEqual(response.status_code, 201, response.text)
        manager = RenderManager(queue_mode="celery")
        with patch("app.celery_app.celery_app.send_task", side_effect=lambda *args, **kwargs: SimpleNamespace(id=kwargs["task_id"])):
            job = manager.create(NodeGraph(), [], SceneConfig(), "# generated", project_id,
                                 "scene-a", "revision-a", "Main scene")

        history = self.client.get(f"/api/projects/{project_id}/renders")
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual([item["id"] for item in history.json()], [job.id])
        self.assertEqual(history.json()[0]["sceneId"], "scene-a")
        self.assertEqual(history.json()[0]["revision"], "revision-a")
        self.assertEqual(history.json()[0]["sceneName"], "Main scene")
        removed = self.client.delete(f"/api/projects/{project_id}")
        self.assertEqual(removed.status_code, 204)
        persisted_job = manager.get(job.id)
        self.assertEqual(persisted_job.status if persisted_job else None, "queued")
        self.assertIsNone(persisted_job.project_id if persisted_job else "unexpected missing job")
        self.assertEqual(persisted_job.scene_id if persisted_job else None, "scene-a")
        self.assertEqual(persisted_job.revision if persisted_job else None, "revision-a")

    def test_invalid_graph_cannot_be_queued_for_render(self) -> None:
        response = self.client.post("/api/renders", json={
            "graph": {"nodes": [{"id": "draw", "componentId": "animation.create"}], "edges": []},
            "timeline": [{"nodeId": "draw", "start": 0, "duration": 1}],
        })
        self.assertEqual(response.status_code, 422)
        self.assertTrue(response.json()["detail"])

    def test_unknown_component_is_rejected_by_validator(self) -> None:
        response = self.client.post("/api/graphs/validate", json={
            "graph": {"nodes": [{"id": "mystery", "componentId": "python.run_anything"}], "edges": []},
            "timeline": [],
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["valid"])
        self.assertEqual(response.json()["issues"][0]["code"], "component.unknown")

    def test_graph_validation_reports_coordinate_capability_mismatch(self) -> None:
        response = self.client.post("/api/graphs/validate", json={
            "graph": {"nodes": [
                {"id": "circle", "componentId": "geometry.circle"},
                {"id": "plot", "componentId": "geometry.function_graph"},
            ], "edges": [{
                "id": "circle-axes", "source": "circle", "target": "plot",
                "sourceHandle": "object", "targetHandle": "axes",
            }]},
            "timeline": [],
        })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["valid"])
        issue = next(issue for issue in response.json()["issues"]
                     if issue["code"] == "edge.capability_mismatch")
        self.assertEqual(issue["edgeId"], "circle-axes")
        self.assertIn("coordinate_system", issue["message"])

    def test_graph_validation_accepts_axes_for_function_graph_input(self) -> None:
        response = self.client.post("/api/graphs/validate", json={
            "graph": {"nodes": [
                {"id": "axes", "componentId": "geometry.axes"},
                {"id": "plot", "componentId": "geometry.function_graph"},
            ], "edges": [{
                "id": "axes-plot", "source": "axes", "target": "plot",
                "sourceHandle": "object", "targetHandle": "axes",
            }]},
            "timeline": [],
        })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["valid"], response.json()["issues"])


if __name__ == "__main__":
    unittest.main()
