from __future__ import annotations

import os
import io
import tempfile
import unittest
from uuid import uuid4
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import Mock

from fastapi.testclient import TestClient

from app.main import app
from app.main import render_manager as api_render_manager
from app.registry import COMPONENTS, COMPONENT_BY_ID
from app.artifact_storage import S3ArtifactStore
from app.knowledge import knowledge_index
from app.db import session_scope
from app.models import RenderJobRecord
from app.rendering import RenderManager
from app.schemas import GeneratedGraphAddition, GraphRepairResponse, NodeExplanationContent, NodeGraph, ProjectAsset, ProjectDocument, SceneConfig
from app.storage import save_project
from app.upstream_docs import UpstreamDocsLoadResult


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.previous_data_dir = os.environ.get("MANIM_STUDIO_DATA_DIR")
        os.environ["MANIM_STUDIO_DATA_DIR"] = self.temp_dir.name
        self.client = TestClient(app)

    def tearDown(self) -> None:
        if self.previous_data_dir is None:
            os.environ.pop("MANIM_STUDIO_DATA_DIR", None)
        else:
            os.environ["MANIM_STUDIO_DATA_DIR"] = self.previous_data_dir
        self.temp_dir.cleanup()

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
        with patch("app.main.load_upstream_api_records", return_value=result), \
                patch("app.knowledge.installed_manim_version", return_value="0.21.0"), \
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

        with patch("app.main.configured_provider", return_value=FakeProvider()):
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
        with patch("app.main.render_manager.preview_frame", return_value=(b"\x89PNG\r\n\x1a\nframe", 1234)) as preview:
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
        with patch("app.main.render_manager.preview_frame") as preview:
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
        with patch("app.main.configured_provider", return_value=CircleProvider()):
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

        with patch("app.main.configured_provider", return_value=FakeProvider()):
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

        with patch("app.main.configured_provider", return_value=ProjectionProvider()):
            response = self.client.post("/api/ai/generate-graph", json={
                "prompt": "Drop a perpendicular to resolve a vector in another direction",
            })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["graph"]["edges"]), 3)

    def test_graph_repair_returns_only_a_valid_replacement_graph(self) -> None:
        class FakeProvider:
            def repair(self, prompt, candidates, graph, timeline, issues, retrieval_evidence):
                assert "animation input is not connected" in issues
                assert any(component["id"] == "animation.create" for component in candidates)
                return GraphRepairResponse.model_validate({
                    "graph": {
                        "schemaVersion": "1.0.0",
                        "nodes": [
                            {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1.2}, "position": {"x": 150, "y": 80}},
                            {"id": "draw", "componentId": "animation.create", "parameters": {}, "position": {"x": 430, "y": 80}},
                        ],
                        "edges": [{"id": "circle-draw", "source": "circle", "target": "draw", "sourceHandle": "object", "targetHandle": "object"}],
                    },
                    "timeline": [{"id": "event-draw", "nodeId": "draw", "start": 0, "duration": 1.2}],
                    "summary": "Connected the circle to Create.",
                })

        with patch("app.main.configured_provider", return_value=FakeProvider()):
            response = self.client.post("/api/ai/repair-graph", json={
                "prompt": "Repair the disconnected animation.",
                "graph": {"nodes": [{"id": "draw", "componentId": "animation.create"}], "edges": []},
                "timeline": [{"id": "event-draw", "nodeId": "draw", "start": 0, "duration": 1}],
                "issues": ["animation input is not connected"],
            })

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["summary"], "Connected the circle to Create.")
        self.assertEqual([node["componentId"] for node in response.json()["graph"]["nodes"]], ["geometry.circle", "animation.create"])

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
            send_task.assert_called_once_with("manim_studio.render_job", args=[job_id], task_id=job_id)
            reopened = RenderManager(queue_mode="worker").get(job_id)
            self.assertEqual(reopened.status if reopened else None, "queued")
            cancelled = manager.cancel(job_id)
            self.assertEqual(cancelled.status if cancelled else None, "cancelled")
            revoke.assert_called_once_with(job_id, terminate=False)
            worker_result = RenderManager(queue_mode="worker").run_queued(job_id)
            self.assertEqual(worker_result.status if worker_result else None, "cancelled")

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

        s3_client = Mock()
        manager = RenderManager(queue_mode="celery", artifact_store=S3ArtifactStore("studio-artifacts", s3_client))
        with patch("app.celery_app.celery_app.send_task", side_effect=lambda *args, **kwargs: SimpleNamespace(id=kwargs["task_id"])):
            queued = manager.create(NodeGraph(), [], SceneConfig(), "# generated", None)

        class FinishedProcess:
            returncode = 0

            @staticmethod
            def poll() -> int:
                return 0

        def render_to_mp4(command, **kwargs):
            media_dir = Path(command[command.index("--media_dir") + 1])
            output = media_dir / "videos" / "scene" / "480p30" / "GeneratedScene.mp4"
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(b"\x00\x00\x00\x18ftyp" + b"0" * 1024)
            return FinishedProcess()

        with patch("app.rendering.subprocess.Popen", side_effect=render_to_mp4):
            completed = manager.run_queued(queued.id)

        self.assertEqual(completed.status if completed else None, "succeeded")
        s3_client.upload_file.assert_called_once()
        upload_args = s3_client.upload_file.call_args
        self.assertEqual(upload_args.args[1:], ("studio-artifacts", f"renders/{queued.id}/output.mp4"))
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
