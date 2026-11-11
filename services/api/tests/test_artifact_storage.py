from __future__ import annotations

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app.artifact_storage import LocalArtifactStore, S3ArtifactStore, create_artifact_store


class S3ArtifactStoreTests(unittest.TestCase):
    def test_local_store_persists_under_data_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "data"
            source = Path(directory) / "render.mp4"
            source.write_bytes(b"video")
            with patch("app.storage.data_root", return_value=root):
                location = LocalArtifactStore().persist_file(source, "renders/job-123/output.mp4")

            target = root / "renders" / "job-123" / "output.mp4"
            self.assertEqual(Path(location), target)
            self.assertEqual(target.read_bytes(), b"video")

    def test_upload_uses_prefixed_safe_key_and_returns_location(self) -> None:
        client = Mock()
        store = S3ArtifactStore("studio-artifacts", client, prefix="dev/animations")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "output.mp4"
            source.write_bytes(b"video")
            location = store.persist_file(source, "renders/job-123/output.mp4")

        self.assertEqual(location, "s3://studio-artifacts/dev/animations/renders/job-123/output.mp4")
        client.upload_file.assert_called_once_with(
            str(source), "studio-artifacts", "dev/animations/renders/job-123/output.mp4",
            ExtraArgs={"ContentType": "video/mp4"},
        )

    def test_rejects_traversal_in_object_key(self) -> None:
        store = S3ArtifactStore("studio-artifacts", Mock())
        with self.assertRaises(ValueError):
            store._key("renders/../private.mp4")

    def test_reads_s3_stream_and_closes_it(self) -> None:
        client = Mock()
        body = io.BytesIO(b"render log")
        client.get_object.return_value = {"Body": body}
        store = S3ArtifactStore("studio-artifacts", client)

        self.assertEqual(store.read_text("s3://studio-artifacts/renders/job-123/render.log"), "render log")
        client.get_object.assert_called_once_with(Bucket="studio-artifacts", Key="renders/job-123/render.log")
        self.assertTrue(body.closed)

    def test_s3_assets_keep_declared_content_type_and_can_be_deleted(self) -> None:
        client = Mock()
        store = S3ArtifactStore("studio-artifacts", client, prefix="project-files")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "diagram.svg"
            source.write_text("<svg/>", encoding="utf-8")
            location = store.persist_file(source, "projects/p/assets/a/diagram.svg", "image/svg+xml")

        self.assertEqual(location, "s3://studio-artifacts/project-files/projects/p/assets/a/diagram.svg")
        client.upload_file.assert_called_once_with(
            str(source), "studio-artifacts", "project-files/projects/p/assets/a/diagram.svg",
            ExtraArgs={"ContentType": "image/svg+xml"},
        )
        store.delete(location)
        client.delete_object.assert_called_once_with(
            Bucket="studio-artifacts", Key="project-files/projects/p/assets/a/diagram.svg"
        )

    def test_factory_passes_s3_compatible_configuration_to_boto3(self) -> None:
        options = {
            "MANIM_STUDIO_ARTIFACT_STORE": "s3",
            "MANIM_STUDIO_S3_BUCKET": "studio-artifacts",
            "MANIM_STUDIO_S3_ENDPOINT_URL": "http://minio:9000",
            "MANIM_STUDIO_S3_REGION": "us-east-1",
            "MANIM_STUDIO_S3_PREFIX": "dev",
            "MANIM_STUDIO_S3_ADDRESSING_STYLE": "path",
            "MANIM_STUDIO_S3_ACCESS_KEY_ID": "local-access",
            "MANIM_STUDIO_S3_SECRET_ACCESS_KEY": "local-secret",
        }
        fake_client = Mock()
        with patch.dict(os.environ, options, clear=False), patch("boto3.client", return_value=fake_client) as client_factory:
            store = create_artifact_store()

        self.assertIsInstance(store, S3ArtifactStore)
        self.assertEqual(store.prefix, "dev")
        client_factory.assert_called_once()
        kwargs = client_factory.call_args.kwargs
        self.assertEqual(kwargs["endpoint_url"], "http://minio:9000")
        self.assertEqual(kwargs["aws_access_key_id"], "local-access")
        self.assertEqual(kwargs["aws_secret_access_key"], "local-secret")
        self.assertEqual(kwargs["config"].s3, {"addressing_style": "path"})


if __name__ == "__main__":
    unittest.main()
