from __future__ import annotations

import unittest
from dataclasses import replace

from app.retrieval.knowledge import KnowledgeIndex
from app.retrieval.vector_store import QdrantVectorStore, VectorStoreError


class FakeVectorStore(QdrantVectorStore):
    def __init__(self) -> None:
        super().__init__(url="http://qdrant.test", collection="test-collection")
        self.calls = []
        self.created = False
        self.points = {}

    def _request(self, method, path, body=None):
        self.calls.append((method, path, body))
        if method == "GET" and not self.created:
            raise VectorStoreError("not found", status_code=404)
        if method == "PUT" and path == self._collection_path:
            self.created = True
            return {"status": "ok"}
        if method == "GET":
            return {"result": {"config": {"params": {"vectors": {"size": 2, "distance": "Cosine"}}}}}
        if method == "POST" and path.endswith("/points/query"):
            return {"result": {"points": [{"id": "point", "score": 0.9, "payload": {"recordId": "registry:geometry.circle"}}]}}
        if method == "POST" and path.endswith("/points"):
            return {"result": [
                {"id": point_id, "payload": {"contentHash": self.points[point_id]["payload"]["contentHash"]}}
                for point_id in body["ids"] if point_id in self.points
            ]}
        if method == "PUT" and "points?wait=true" in path:
            self.points.update({point["id"]: point for point in body["points"]})
            return {"status": "ok"}
        return {"status": "ok"}


class QdrantAdapterTests(unittest.TestCase):
    def test_ensures_collection_upserts_stable_ids_and_queries(self) -> None:
        store = FakeVectorStore()
        records = KnowledgeIndex().records[:2]
        vectors = [[0.1, 0.2], [0.3, 0.4]]

        self.assertEqual(store.records_requiring_update(records, "test-model", 2), records)
        self.assertEqual(store.upsert_records(records, vectors, 2, "test-model"), 2)
        upsert = next(call for call in store.calls if call[0] == "PUT" and "points" in call[1])
        point = upsert[2]["points"][0]
        self.assertEqual(point["id"], store.point_id(records[0].id))
        self.assertEqual(point["payload"]["recordId"], records[0].id)
        self.assertEqual(point["payload"]["embeddingModel"], "test-model")
        self.assertEqual(len(point["payload"]["contentHash"]), 64)
        self.assertEqual(store.records_requiring_update(records, "test-model", 2), [])
        changed = replace(records[0], text=f"{records[0].text} changed")
        self.assertEqual(store.records_requiring_update([changed], "test-model", 2), [changed])
        self.assertEqual(store.query([0.1, 0.2], model="test-model")[0]["payload"]["recordId"], "registry:geometry.circle")
        query = next(call for call in store.calls if call[0] == "POST" and call[1].endswith("/points/query"))
        self.assertEqual(query[2]["filter"]["must"][0]["match"]["value"], "test-model")

    def test_refuses_existing_collection_with_incompatible_dimensions(self) -> None:
        store = FakeVectorStore()
        store.created = True
        with self.assertRaisesRegex(VectorStoreError, "has dimension 2"):
            store.ensure_collection(3)


if __name__ == "__main__":
    unittest.main()
