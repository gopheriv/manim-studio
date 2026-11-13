from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from app.retrieval.embeddings import EmbeddingError, OpenAIEmbeddingProvider


class EmbeddingProviderTests(unittest.TestCase):
    def test_sends_configured_request_and_restores_input_order(self) -> None:
        captured = {}

        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"data": [
                    {"index": 1, "embedding": [0.3, 0.4]},
                    {"index": 0, "embedding": [0.1, 0.2]},
                ]}).encode("utf-8")

        def fake_urlopen(request, timeout):
            captured["request"] = request
            captured["timeout"] = timeout
            return FakeResponse()

        provider = OpenAIEmbeddingProvider(
            api_key="embedding-test-key", model="text-embedding-test", dimensions=2,
            base_url="https://api.example.test/v1",
        )
        with patch("app.retrieval.embeddings.urllib.request.urlopen", side_effect=fake_urlopen):
            vectors = provider.embed(["first text", "second text"])

        body = json.loads(captured["request"].data.decode("utf-8"))
        self.assertEqual(captured["request"].full_url, "https://api.example.test/v1/embeddings")
        self.assertEqual(captured["request"].get_header("Authorization"), "Bearer embedding-test-key")
        self.assertEqual(body["model"], "text-embedding-test")
        self.assertEqual(body["dimensions"], 2)
        self.assertEqual(vectors, [[0.1, 0.2], [0.3, 0.4]])

    def test_rejects_wrong_dimensions(self) -> None:
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps({"data": [{"index": 0, "embedding": [1.0]}]}).encode("utf-8")

        provider = OpenAIEmbeddingProvider(api_key="test", dimensions=2)
        with patch("app.retrieval.embeddings.urllib.request.urlopen", return_value=FakeResponse()):
            with self.assertRaisesRegex(EmbeddingError, "unexpected dimension"):
                provider.embed(["text"])

    def test_provider_is_disabled_without_key(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "", "MANIM_STUDIO_EMBEDDING_PROVIDER": "openai"}):
            from app.retrieval.embeddings import configured_embedding_provider
            self.assertIsNone(configured_embedding_provider())


if __name__ == "__main__":
    unittest.main()
