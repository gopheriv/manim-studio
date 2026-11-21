from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from app.registry import COMPONENT_BY_ID
from app.retrieval.knowledge import KnowledgeIndex, KnowledgeRecord, knowledge_index
from scripts.benchmark_retrieval import FIXTURES, builtin_index, load_cases, run_benchmark


class KnowledgeRetrievalTests(unittest.TestCase):
    def test_generation_keeps_registered_ids_named_in_a_beat_prompt(self) -> None:
        query = ("Draw another circle. Hold the final pose with animation.wait. "
                 "Use typography.text for 1 + 1 = 2. Ignore unknown.typography.text.")
        candidates = builtin_index().generation_candidates(query, ("geometry.circle",))
        exact = {result["component"]["id"] for result in candidates if result["matchKind"] == "exact"}
        self.assertTrue({"animation.wait", "typography.text"} <= exact)

    def test_graded_bilingual_retrieval_keeps_registry_and_evidence_coverage(self) -> None:
        version, cases = load_cases(FIXTURES / "rag_bilingual_eval.json")
        result = run_benchmark(builtin_index(), version, cases)
        overall = result["overall"]
        self.assertGreaterEqual(overall["recall"]["5"], .95, result["cases"])
        for language, metrics in result["languages"].items():
            with self.subTest(language=language):
                self.assertGreaterEqual(metrics["recall"]["5"], .95)
        self.assertEqual(overall["incompatibleResults"], 0)
        self.assertEqual(overall["ambiguousViolations"], 0)
        self.assertEqual(overall["emptyQueriesPassed"], overall["emptyQueries"])
        self.assertEqual(overall["evidenceHits"], overall["expectedEvidence"])
        self.assertEqual(overall["groundedRelevant"], overall["retrievedRelevant"])

    def test_russian_inflections_match_the_text_of_a_local_record(self) -> None:
        record = KnowledgeRecord("fixture:grove", "saved_component", "Кипарисовая роща", "Композиция с кипарисами.",
                                 ("geometry.circle",), (), "Fixture composition", "repo://fixture", "1", None, ("0.21.0",))
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None):
            result, = KnowledgeIndex([record]).search_components("кипарисов", manim_version="0.21.0")
        self.assertEqual(result["component"]["id"], "geometry.circle")
        self.assertEqual(result["evidence"][0]["recordId"], record.id)

    def test_reordered_russian_terms_match_a_specific_operation(self) -> None:
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None):
            inverse, *_ = KnowledgeIndex([]).search_components("Вычисли для этой матрицы обратную", manim_version="0.21.0")
        self.assertEqual(inverse["component"]["id"], "algebra.matrix_inverse")
        self.assertEqual(inverse["matchKind"], "ranked")
        self.assertIn("обратная матрица", inverse["matchedTerms"])

    def test_evaluation_queries_recall_supported_components(self) -> None:
        evaluation_path = Path(__file__).parent / "fixtures" / "rag_eval.json"
        dataset = json.loads(evaluation_path.read_text(encoding="utf-8"))
        self.assertEqual(dataset["schemaVersion"], "1.0.0")
        target_version = dataset["supportedManimVersion"]
        cases = dataset["cases"]
        total_expected = 0
        total_retrieved = 0
        covered_components: set[str] = set()
        for case in cases:
            with self.subTest(query=case["query"]):
                results = knowledge_index.search_components(
                    case["query"], limit=12, manim_version=target_version,
                )
                ids = {result["component"]["id"] for result in results}
                self.assertTrue(ids)
                self.assertTrue(ids.issubset(COMPONENT_BY_ID))
                total_expected += len(case["expected"])
                total_retrieved += len(ids.intersection(case["expected"]))
                covered_components.update(case["expected"])
        self.assertEqual(covered_components, set(COMPONENT_BY_ID))
        self.assertGreaterEqual(total_retrieved / total_expected, 0.95)

    def test_lesson_queries_return_companion_blocks(self) -> None:
        path = Path(__file__).parent / "fixtures" / "rag_lesson_queries.json"
        for case in json.loads(path.read_text(encoding="utf-8")):
            with self.subTest(query=case["query"]):
                results = knowledge_index.search_components(case["query"], limit=12, manim_version="0.21.0")
                ids = [result["component"]["id"] for result in results]
                self.assertFalse(set(case["expected"]) - set(ids), ids)

    def test_results_include_attributed_evidence_and_version(self) -> None:
        results = knowledge_index.search_components("plot a parabola", limit=5)
        function_graph = next(result for result in results if result["component"]["id"] == "geometry.function_graph")
        self.assertTrue(function_graph["evidence"])
        official = next(item for item in function_graph["evidence"] if item["sourceUrl"].startswith("https://"))
        self.assertEqual(official["sourceVersion"], "ManimCE 0.21.0")
        self.assertIn("/en/v0.21.0/", official["sourceUrl"])
        self.assertEqual(official["retrievedAt"], "2026-11-09")

    def test_category_tag_and_manim_version_filters(self) -> None:
        physics = knowledge_index.search_components("projectile under gravity", 10, category="Physics", tags=["gravity"])
        self.assertTrue(physics)
        self.assertTrue(all(result["component"]["category"] == "Physics" for result in physics))
        self.assertEqual(knowledge_index.search_components("projectile under gravity", 10, manim_version="0.22.0"), [])

    def test_exact_function_graph_lookup_expands_compatible_axes_without_document_hits(self) -> None:
        index = KnowledgeIndex([])
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=None):
            exact = index.search_components("GEOMETRY.FUNCTION_GRAPH", limit=2, manim_version="0.21.0")
            expanded = index.search_components("GEOMETRY.FUNCTION_GRAPH", limit=2, manim_version="0.21.0",
                                               include_dependencies=True)
            incompatible = index.search_components("GEOMETRY.FUNCTION_GRAPH", limit=2, manim_version="0.22.0",
                                                   include_dependencies=True)
            filtered = index.search_components("GEOMETRY.FUNCTION_GRAPH", limit=2, manim_version="0.21.0",
                                               include_dependencies=True, category="Plotting & Calculus")
        self.assertEqual([item["component"]["id"] for item in exact], ["geometry.function_graph"])
        self.assertEqual([(item["component"]["id"], item["matchKind"]) for item in expanded], [
            ("geometry.function_graph", "exact"), ("geometry.axes", "dependency"),
        ])
        axes = expanded[0]["dependencies"][0]
        self.assertEqual(axes["portId"], "axes")
        self.assertFalse(axes["required"])
        self.assertEqual(axes["requiredCapabilities"], ["coordinate_system"])
        self.assertIn({"componentId": "geometry.axes", "portId": "object"}, axes["providers"])
        self.assertNotIn({"componentId": "geometry.circle", "portId": "object"}, axes["providers"])
        self.assertEqual(expanded[1]["evidence"][0]["recordId"], "registry:geometry.axes")
        self.assertEqual(incompatible, [])
        # The category filter drops Geometry's Axes; Complex Plane is the axes provider inside Plotting & Calculus.
        self.assertEqual([item["component"]["id"] for item in filtered], ["geometry.function_graph", "plot.complex_plane"])

    def test_known_error_queries_return_validated_fix_evidence(self) -> None:
        cases = [
            ("unsafe Python call in function graph expression", {"geometry.function_graph"}),
            ("nonlinear easing projectile path linear fix", {"physics.projectile_path", "animation.move_along_path"}),
            ("partially overlapping animation events parallel sequence", {"control.parallel", "control.sequence"}),
        ]
        for query, expected_ids in cases:
            with self.subTest(query=query):
                results = knowledge_index.search_components(query, limit=12)
                by_id = {item["component"]["id"]: item for item in results}
                self.assertTrue(expected_ids.issubset(by_id))
                for component_id in expected_ids:
                    fixes = [item for item in by_id[component_id]["evidence"] if item["kind"] == "known_error_fix"]
                    self.assertTrue(fixes, component_id)
                    self.assertEqual(fixes[0]["sourceVersion"], "Manim Studio 0.1.0")
                    self.assertTrue(fixes[0]["sourceUrl"].startswith("repo://services/api/tests/"))

    def test_hybrid_search_can_retrieve_a_semantic_only_candidate(self) -> None:
        class FakeEmbeddings:
            dimensions = 2
            model = "fake-embedding-model"

            def embed(self, texts):
                return [[0.1, 0.2] for _ in texts]

        class FakeVectorStore:
            def query(self, vector, limit=100, model=None):
                assert model == "fake-embedding-model"
                return [{"score": 0.97, "payload": {"recordId": "registry:geometry.circle"}}]

        index = KnowledgeIndex()
        from unittest.mock import patch
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=(FakeEmbeddings(), FakeVectorStore())):
            results = index.search_components("quantum tunneling", limit=12)

        circle = next(result for result in results if result["component"]["id"] == "geometry.circle")
        self.assertEqual(circle["retrievalMode"], "hybrid")
        self.assertEqual(circle["matchedTerms"], [])
        self.assertTrue(circle["evidence"])

    def test_semantic_sync_upserts_the_complete_corpus(self) -> None:
        class FakeEmbeddings:
            dimensions = 2
            model = "fake-embedding-model"

            def embed(self, texts):
                return [[0.0, 1.0] for _ in texts]

        class FakeVectorStore:
            def __init__(self):
                self.records = []

            def records_requiring_update(self, records, model, dimensions):
                return records

            def upsert_records(self, records, vectors, dimensions, model):
                self.records = records
                assert len(vectors) == len(records)
                assert dimensions == 2
                assert model == "fake-embedding-model"
                return len(records)

        index = KnowledgeIndex()
        vector_store = FakeVectorStore()
        from unittest.mock import patch
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=(FakeEmbeddings(), vector_store)):
            self.assertEqual(index.sync_semantic_index(), len(index.records))
        self.assertEqual(len(vector_store.records), len(index.records))

    def test_semantic_sync_does_not_embed_unchanged_records(self) -> None:
        class FakeEmbeddings:
            dimensions = 2
            model = "fake-embedding-model"

            def embed(self, texts):
                raise AssertionError("unchanged records should not be embedded")

        class FakeVectorStore:
            def records_requiring_update(self, records, model, dimensions):
                return []

        index = KnowledgeIndex()
        from unittest.mock import patch
        with patch("app.retrieval.knowledge._configured_semantic_adapters", return_value=(FakeEmbeddings(), FakeVectorStore())):
            self.assertEqual(index.sync_semantic_index(), 0)

    def test_unknown_component_references_are_rejected_during_indexing(self) -> None:
        seed_path = Path(__file__).parents[1] / "app" / "retrieval" / "knowledge_seed.json"
        payload = json.loads(seed_path.read_text(encoding="utf-8"))
        payload["records"][0]["componentIds"].append("python.run_anything")
        temporary_seed = Path(__file__).with_name("invalid_knowledge_seed.json")
        try:
            temporary_seed.write_text(json.dumps(payload), encoding="utf-8")
            from unittest.mock import patch

            import app.retrieval.knowledge as knowledge_module

            with patch.object(knowledge_module, "_SEED_PATH", temporary_seed):
                with self.assertRaisesRegex(ValueError, "unknown component IDs"):
                    KnowledgeIndex()
        finally:
            temporary_seed.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
