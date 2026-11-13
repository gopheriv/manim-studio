from __future__ import annotations

import json
import tempfile
import unittest
import zlib
from unittest.mock import patch

from app.retrieval.upstream_docs import (
    UpstreamDocsError,
    UpstreamDocsLoadResult,
    load_cached_upstream_docs,
    load_upstream_api_records,
    parse_sphinx_inventory,
    save_upstream_docs_cache,
)


def _inventory(version: str, rows: list[tuple[str, str, str, str]]) -> bytes:
    body = "\n".join(f"{name} {role} 1 {uri} {display}" for name, role, uri, display in rows).encode()
    header = (
        f"# Sphinx inventory version 2\n# Project: Manim\n# Version: {version}\n"
        "# The remainder of this file is compressed using zlib.\n"
    ).encode()
    return header + zlib.compress(body)


class UpstreamDocsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.version = "0.21.0"
        self.circle_page = "reference/Circle.html"
        self.scene_page = "reference/Scene.html"
        self.inventory = _inventory(self.version, [
            ("manim.mobject.geometry.arc.Circle", "py:class", f"{self.circle_page}#manim.mobject.geometry.arc.Circle", "Circle"),
            ("manim.mobject.geometry.arc.Circle.get_radius", "py:method", f"{self.circle_page}#manim.mobject.geometry.arc.Circle.get_radius", "get_radius"),
            ("manim.scene.scene.Scene", "py:class", f"{self.scene_page}#manim.scene.scene.Scene", "Scene"),
            ("tutorial", "std:doc", "tutorial.html", "Tutorial"),
            ("evil", "py:class", "../evil.html", "evil"),
        ])
        self.html = (
            "<html><head><title>Circle — Manim Community v0.21.0</title></head><body>"
            "<nav><p>Sidebar should not be indexed.</p></nav><main>"
            "<h1>Circle</h1><p>A circular mobject with a configurable radius.</p>"
            "<h2>Parameters</h2><p>The radius is measured in scene units.</p>"
            "<pre><code>Circle(radius=2)</code></pre></main></body></html>"
        ).encode()

    def test_parses_python_inventory_entries_and_rejects_mismatched_version(self) -> None:
        objects = parse_sphinx_inventory(self.inventory, expected_version=self.version)
        self.assertEqual(len(objects), 3)
        self.assertEqual(objects[0].name, "manim.mobject.geometry.arc.Circle")
        with self.assertRaisesRegex(UpstreamDocsError, "reports"):
            parse_sphinx_inventory(self.inventory, expected_version="0.20.0")
        versionless_inventory = _inventory("", [
            ("manim.mobject.geometry.arc.Circle", "py:class", f"{self.circle_page}#Circle", "Circle"),
        ])
        self.assertEqual(len(parse_sphinx_inventory(versionless_inventory, expected_version=self.version)), 1)

    def test_crawls_versioned_pages_into_attributed_chunks_with_component_links(self) -> None:
        pages = {
            f"https://docs.manim.community/en/v{self.version}/{self.circle_page}": self.html,
            f"https://docs.manim.community/en/v{self.version}/{self.scene_page}": b"<main><h1>Scene</h1><p>Scene API.</p></main>",
        }

        def fetcher(url: str, _timeout: float, _max_bytes: int) -> bytes:
            if url.endswith("objects.inv"):
                return self.inventory
            return pages[url]

        result = load_upstream_api_records(
            self.version,
            fetcher=fetcher,
            max_pages=10,
            retrieved_at="2026-11-09",
        )

        self.assertEqual(result.pages_discovered, 2)
        self.assertEqual(result.pages_fetched, 2)
        self.assertEqual(result.pages_failed, 0)
        circle_records = [record for record in result.records if record["source_url"].endswith("Circle.html")]
        self.assertTrue(circle_records)
        self.assertTrue(all({"geometry.circle", "plot.discontinuity_marker"} <= set(record["component_ids"])
                            for record in circle_records))
        self.assertTrue(all(record["kind"] == "api_class" for record in circle_records))
        self.assertTrue(all("manim.mobject.geometry.arc.Circle" in record["text"] for record in circle_records))
        self.assertTrue(all(record["source_version"] == self.version for record in circle_records))
        self.assertTrue(all(record["retrieved_at"] == "2026-11-09" for record in circle_records))
        combined_text = " ".join(record["text"] for record in circle_records)
        self.assertIn("radius is measured in scene units", combined_text)
        self.assertNotIn("Sidebar should not be indexed", combined_text)
        self.assertTrue(all(record["source_url"].startswith("https://docs.manim.community/en/v0.21.0/") for record in circle_records))

    def test_page_limit_is_reported(self) -> None:
        def fetcher(url: str, _timeout: float, _max_bytes: int) -> bytes:
            if url.endswith("objects.inv"):
                return self.inventory
            return self.html

        result = load_upstream_api_records(self.version, fetcher=fetcher, max_pages=1, retrieved_at="2026-11-09")

        self.assertEqual(result.pages_discovered, 2)
        self.assertEqual(result.pages_skipped, 1)
        self.assertEqual(result.pages_failed, 0)
        self.assertTrue(result.records)

    def test_total_text_budget_is_reported_as_skipped_manual_pages(self) -> None:
        def fetcher(url: str, _timeout: float, _max_bytes: int) -> bytes:
            if url.endswith("objects.inv"):
                return self.inventory
            return self.html

        with patch("app.retrieval.upstream_docs._MAX_INDEXED_TEXT_CHARS", 1):
            result = load_upstream_api_records(self.version, fetcher=fetcher, max_pages=10, retrieved_at="2026-11-09")

        self.assertEqual(result.pages_discovered, 2)
        self.assertEqual(result.pages_skipped, 1)
        self.assertEqual(result.pages_fetched, 2)
        self.assertEqual(len(result.indexed_page_urls), 1)

    def test_failed_page_does_not_discard_successful_manual_pages(self) -> None:
        def fetcher(url: str, _timeout: float, _max_bytes: int) -> bytes:
            if url.endswith("objects.inv"):
                return self.inventory
            if url.endswith("Circle.html"):
                return self.html
            raise UpstreamDocsError("offline")

        result = load_upstream_api_records(self.version, fetcher=fetcher, max_pages=10, retrieved_at="2026-11-09")

        self.assertEqual(result.pages_fetched, 1)
        self.assertEqual(result.pages_failed, 1)
        self.assertEqual(result.pages_skipped, 0)
        self.assertTrue(result.records)

    def test_cache_is_versioned_and_kept_under_configured_data_directory(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, patch.dict("os.environ", {"MANIM_STUDIO_DATA_DIR": data_dir}):
            result = UpstreamDocsLoadResult(
                version=self.version,
                records=[{
                    "id": "manim-manual:test:0",
                    "kind": "api_class",
                    "title": "Circle",
                    "text": "Circle is an API class.",
                    "component_ids": ("geometry.circle",),
                    "tags": ("manim",),
                    "source_title": "Manim reference",
                    "source_url": f"https://docs.manim.community/en/v{self.version}/reference/Circle.html",
                    "source_version": self.version,
                    "retrieved_at": "2026-11-09",
                    "supported_manim_versions": (self.version,),
                }],
                pages_discovered=1,
                pages_fetched=1,
                pages_failed=0,
                pages_skipped=0,
            )
            path = save_upstream_docs_cache(result)

            cached = load_cached_upstream_docs(self.version)
            self.assertTrue(path.is_file())

        self.assertEqual(cached[0]["id"], "manim-manual:test:0")
        self.assertEqual(cached[0]["component_ids"], ["geometry.circle"])
        self.assertEqual(load_cached_upstream_docs("0.20.0"), [])

    def test_cached_official_records_are_loaded_into_hybrid_component_evidence(self) -> None:
        from app.retrieval.knowledge import KnowledgeIndex

        with tempfile.TemporaryDirectory() as data_dir, patch.dict("os.environ", {"MANIM_STUDIO_DATA_DIR": data_dir}):
            result = UpstreamDocsLoadResult(
                version=self.version,
                records=[{
                    "id": "manim-manual:test:0",
                    "kind": "api_class",
                    "title": "Circle reference",
                    "text": "The Circle mobject is a circular shape with a configurable radius measured in scene units.",
                    "component_ids": ("geometry.circle",),
                    "tags": ("manim", "circle", "radius"),
                    "source_title": "ManimCE Reference Manual 0.21.0: Circle",
                    "source_url": f"https://docs.manim.community/en/v{self.version}/reference/Circle.html",
                    "source_version": self.version,
                    "retrieved_at": "2026-11-09",
                    "supported_manim_versions": (self.version,),
                }],
                pages_discovered=1,
                pages_fetched=1,
                pages_failed=0,
                pages_skipped=0,
            )
            save_upstream_docs_cache(result)
            with patch("app.retrieval.knowledge.installed_manim_version", return_value=self.version):
                index = KnowledgeIndex()

        results = index.search_components("official circle radius measured in scene units", limit=5, manim_version=self.version)
        circle = next(result for result in results if result["component"]["id"] == "geometry.circle")
        self.assertTrue(any(item["kind"] == "api_class" and item["sourceVersion"] == self.version for item in circle["evidence"]))

    def test_cache_rejects_unknown_component_ids(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, patch.dict("os.environ", {"MANIM_STUDIO_DATA_DIR": data_dir}):
            result = UpstreamDocsLoadResult(
                version=self.version,
                records=[{
                    "id": "manim-manual:bad:0",
                    "kind": "api_class",
                    "title": "Bad",
                    "text": "invalid mapping",
                    "component_ids": ("fake.component",),
                    "tags": (),
                    "source_title": "Manim reference",
                    "source_url": f"https://docs.manim.community/en/v{self.version}/reference/Bad.html",
                    "source_version": self.version,
                    "retrieved_at": "2026-11-09",
                    "supported_manim_versions": (self.version,),
                }],
                pages_discovered=1,
                pages_fetched=1,
                pages_failed=0,
                pages_skipped=0,
            )
            path = save_upstream_docs_cache(result)
            self.assertTrue(path.is_file())
            cache_payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(cache_payload["records"][0]["component_ids"], ["fake.component"])

            self.assertEqual(load_cached_upstream_docs(self.version), [])

    def test_partial_refresh_replaces_fetched_pages_and_keeps_unfetched_cached_pages(self) -> None:
        circle_url = f"https://docs.manim.community/en/v{self.version}/{self.circle_page}"
        scene_url = f"https://docs.manim.community/en/v{self.version}/{self.scene_page}"

        def record(record_id: str, title: str, source_url: str, text: str) -> dict[str, object]:
            return {
                "id": record_id,
                "kind": "api_class",
                "title": title,
                "text": text,
                "component_ids": ("geometry.circle",),
                "tags": ("manim",),
                "source_title": f"ManimCE Reference Manual: {title}",
                "source_url": source_url,
                "source_version": self.version,
                "retrieved_at": "2026-11-09",
                "supported_manim_versions": (self.version,),
            }

        with tempfile.TemporaryDirectory() as data_dir, patch.dict("os.environ", {"MANIM_STUDIO_DATA_DIR": data_dir}):
            save_upstream_docs_cache(UpstreamDocsLoadResult(
                version=self.version,
                records=[record("circle:0", "Circle", circle_url, "old circle text"),
                         record("scene:0", "Scene", scene_url, "preserve scene text")],
                pages_discovered=2,
                pages_fetched=2,
                pages_failed=0,
                pages_skipped=0,
                fetched_page_urls=(circle_url, scene_url),
                indexed_page_urls=(circle_url, scene_url),
            ))
            save_upstream_docs_cache(UpstreamDocsLoadResult(
                version=self.version,
                records=[record("circle:0", "Circle", circle_url, "updated circle text")],
                pages_discovered=2,
                pages_fetched=1,
                pages_failed=0,
                pages_skipped=1,
                fetched_page_urls=(circle_url,),
                indexed_page_urls=(circle_url,),
                skipped_page_urls=(scene_url,),
            ))

            cached = {item["id"]: item["text"] for item in load_cached_upstream_docs(self.version)}

        self.assertEqual(cached, {"circle:0": "updated circle text", "scene:0": "preserve scene text"})


if __name__ == "__main__":
    unittest.main()
