from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.registry import COMPONENT_BY_ID, COMPONENTS
from app.retrieval.docs_loader import load_installed_api_records


class InstalledManimDocsLoaderTests(unittest.TestCase):
    def test_unavailable_or_broken_manim_import_leaves_curated_corpus_usable(self) -> None:
        with patch("app.retrieval.docs_loader.importlib.import_module", side_effect=OSError("Cairo is unavailable")):
            records = load_installed_api_records(
                [{**COMPONENT_BY_ID["geometry.circle"], "manimSymbols": ["Circle"]}],
                version="0.21.0",
            )
        self.assertEqual(records, [])

    def test_loads_attributed_versioned_api_docstrings_for_registry_symbols(self) -> None:
        class Circle:
            """A circle mobject with a configurable radius.\n\nThe radius is measured in scene units."""

            def __init__(self, radius: float = 1.0) -> None:
                pass

        records = load_installed_api_records(
            [COMPONENT_BY_ID["geometry.circle"]],
            manim_module=SimpleNamespace(Circle=Circle),
            version="0.21.0",
            retrieved_at="2026-11-09",
        )

        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record["kind"], "api_class")
        self.assertEqual(record["component_ids"], ("geometry.circle",))
        self.assertIn("Circle(radius:", record["title"])
        self.assertIn("1.0", record["title"])
        self.assertIn("radius is measured in scene units", record["text"])
        self.assertEqual(record["source_version"], "0.21.0")
        self.assertEqual(record["supported_manim_versions"], ("0.21.0",))
        self.assertEqual(record["retrieved_at"], "2026-11-09")
        self.assertEqual(record["source_url"], "package://manim/test_docs_loader.InstalledManimDocsLoaderTests.test_loads_attributed_versioned_api_docstrings_for_registry_symbols.<locals>.Circle")

    def test_chunks_long_docstrings_without_losing_documentation(self) -> None:
        class LongDocumentation:
            __doc__ = " ".join(f"Documented behavior sentence {index}." for index in range(100))

        records = load_installed_api_records(
            [{**COMPONENT_BY_ID["geometry.circle"], "manimSymbols": ["Circle"]}],
            manim_module=SimpleNamespace(Circle=LongDocumentation),
            version="0.21.0",
            retrieved_at="2026-11-09",
        )

        self.assertGreater(len(records), 1)
        combined_text = " ".join(record["text"] for record in records)
        self.assertIn("Documented behavior sentence 0.", combined_text)
        self.assertIn("Documented behavior sentence 99.", combined_text)
        self.assertTrue(all(record["component_ids"] == ("geometry.circle",) for record in records))

    def test_every_registry_component_exposes_documentation_references(self) -> None:
        self.assertTrue(all(component["documentationRefs"] for component in COMPONENTS))
        self.assertTrue(COMPONENT_BY_ID["geometry.circle"]["manimSymbols"])
        self.assertEqual(COMPONENT_BY_ID["physics.projectile_path"]["manimSymbols"], [])


if __name__ == "__main__":
    unittest.main()
