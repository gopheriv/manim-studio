"""Integrity and bounds of the process-local verified preview-byte memo."""
from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import render_cache as cache
from app.render_identity import ArtifactManifest, RenderEnvironment, RenderIdentity, VideoVerification


class VerifiedPreviewCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.identity = RenderIdentity(
            irDigest="1" * 64, sourceHash="2" * 64, compilerVersion="fixture",
            renderProfile={"frameRate": 12},
            environment=RenderEnvironment(fingerprint="3" * 64, engineVersion="test", dependencies={},
                                          resources={}, cacheable=True, findings=[]),
        )
        self.memo = cache._VerifiedBytes(max_bytes=32, item_limit=16, max_entries=2)
        self.enterContext(patch.object(cache, "_verified_bytes", self.memo))
        self.digest = self.enterContext(patch.object(cache, "_snapshot_digest", wraps=cache._snapshot_digest))

    def publish(self, tenant: str = "alice", data: bytes = b"frame-one") -> tuple[Path, Path, ArtifactManifest]:
        entry = self.root / tenant / self.identity.cache_key()
        entry.mkdir(parents=True)
        video = entry / f"output-{'a' * 32}.mp4"
        video.write_bytes(data)
        stamp = datetime(2026, 1, 1, tzinfo=UTC)
        manifest = ArtifactManifest(
            identity=self.identity, startedAt=stamp, completedAt=stamp, artifact=video.name, environmentStable=True,
            verification=VideoVerification(sha256=hashlib.sha256(data).hexdigest(), sizeBytes=len(data), codec="h264",
                                           width=16, height=16, frameRate="12/1", duration=1),
        )
        self.write_manifest(entry, manifest)
        return entry, video, manifest

    @staticmethod
    def write_manifest(entry: Path, manifest: ArtifactManifest) -> None:
        (entry / "manifest.json").write_text(manifest.model_dump_json(by_alias=True), encoding="utf-8")

    def test_repeated_hits_skip_hash_but_a_new_manifest_is_rechecked(self) -> None:
        entry, video, manifest = self.publish()
        expected = (video, manifest.verification)
        self.assertEqual(cache.cached_artifact_with_verification(entry, self.identity), expected)
        self.assertEqual(cache.cached_artifact(entry, self.identity), video)
        self.assertEqual(self.digest.call_count, 1)
        self.write_manifest(entry, manifest.model_copy(update={"diagnostics": ["new publication"]}))
        self.assertEqual(cache.cached_artifact_with_verification(entry, self.identity), expected)
        self.assertEqual(self.digest.call_count, 2)
        self.write_manifest(entry, manifest.model_copy(update={"environment_stable": False}))
        self.assertIsNone(cache.cached_artifact_with_verification(entry, self.identity))
        self.write_manifest(entry, manifest)
        self.assertIsNone(cache.cached_artifact(entry, self.identity.model_copy(update={"source_hash": "f" * 64})))
        self.write_manifest(entry, manifest.model_copy(update={
            "verification": manifest.verification.model_copy(update={"decoded": False}),
        }))
        self.assertIsNone(cache.cached_artifact(entry, self.identity))

    def test_equal_size_restored_mtime_still_requires_exact_current_bytes(self) -> None:
        entry, video, _ = self.publish()
        # Model a filesystem with indistinguishable timestamps; never trust a metadata hit alone.
        with patch.object(cache, "_stamp", return_value=(0,)):
            self.assertEqual(cache.cached_artifact(entry, self.identity), video)
            previous = video.stat()
            video.write_bytes(b"frame-two")
            os.utime(video, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            self.assertIsNone(cache.cached_artifact(entry, self.identity))
            self.assertEqual(self.digest.call_count, 1)

    def test_republished_file_is_rehashed_and_wrong_digest_rejected(self) -> None:
        entry, video, _ = self.publish()
        self.assertEqual(cache.cached_artifact(entry, self.identity), video)
        for payload, expected in ((b"frame-one", video), (b"frame-two", None)):
            previous = video.stat()
            replacement = entry / "replacement.mp4"
            replacement.write_bytes(payload)
            os.utime(replacement, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            replacement.replace(video)
            self.assertEqual(cache.cached_artifact(entry, self.identity), expected)
        self.assertEqual(self.digest.call_count, 3)

    def test_shared_content_on_distinct_tenant_paths_never_shares_memo(self) -> None:
        first, a, _ = self.publish("alice")
        second, b, _ = self.publish("bob")
        b.unlink()
        b.hardlink_to(a)
        for entry, path in ((first, a), (second, b), (first, a), (second, b)):
            self.assertEqual(cache.cached_artifact(entry, self.identity), path)
        self.assertEqual(self.digest.call_count, 2)

    def test_oversized_files_stream_verify_each_hit_and_snapshots_evict_by_size_and_count(self) -> None:
        large, video, _ = self.publish("large", b"A" * 17)
        with patch.object(hashlib, "file_digest", wraps=hashlib.file_digest) as streamed:
            for _ in range(2):
                self.assertEqual(cache.cached_artifact(large, self.identity), video)
            self.assertEqual(streamed.call_count, 2)
        for limit, count in ((12, 10), (32, 1)):
            with self.subTest(limit=limit, count=count), patch.object(
                cache, "_verified_bytes", cache._VerifiedBytes(max_bytes=limit, item_limit=16, max_entries=count)
            ):
                first, a, _ = self.publish(f"first-{limit}")
                second, b, _ = self.publish(f"second-{limit}")
                self.digest.reset_mock()
                for entry, path in ((first, a), (second, b), (first, a)):
                    self.assertEqual(cache.cached_artifact(entry, self.identity), path)
                self.assertEqual(self.digest.call_count, 3)

    def test_unstable_open_file_is_not_remembered(self) -> None:
        entry, video, _ = self.publish()
        with video.open("rb") as stream:
            first = os.fstat(stream.fileno())
        changed = SimpleNamespace(st_dev=first.st_dev, st_ino=first.st_ino, st_size=first.st_size,
                                  st_mtime_ns=first.st_mtime_ns + 1, st_ctime_ns=first.st_ctime_ns)
        with patch.object(cache.os, "fstat", side_effect=[first, changed]):
            self.assertIsNone(cache.cached_artifact(entry, self.identity))
        self.assertEqual(cache.cached_artifact(entry, self.identity), video)
        self.assertEqual(self.digest.call_count, 2)
