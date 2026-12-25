"""Remote rendering: the editor sends renders to a private renderer and keeps verified MP4s in its own history.

FakeRenderer speaks the renderer's HTTP protocol but renders nothing: it serves a fixed byte string as the MP4 and a
manifest computed from the submitted scene with the real compiler. It stands in for the renderer machine only.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from app import remote_renderer
from app.compiler import compile_analysis, compiler_version
from app.db import dispose_engines, session_scope
from app.hosted_controls import HostedControls
from app.ir import migrate_editor_scene
from app.main import app
from app.models import RenderJobRecord
from app.remote_renderer import RendererUnavailable, read_token, validate_renderer_url
from app.renderer_gate import RendererGate, check_renderer_configuration, renderer_route_allowed
from app.rendering import RenderManager
from app.schemas import NodeGraph, SceneConfig, TimelineEvent

TOKEN = "test-renderer-token-" + "x" * 24  # A test value, not a credential.
VIDEO = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + bytes(range(256)) * 16
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SCENE = {
    "graph": {"nodes": [{"id": "circle", "componentId": "geometry.circle"},
                        {"id": "draw", "componentId": "animation.create"}],
              "edges": [{"id": "target", "source": "circle", "target": "draw"}]},
    "timeline": [{"id": "draw-event", "nodeId": "draw", "start": 0, "duration": 1}],
    "sceneId": "circle-scene", "revision": "v1", "sceneName": "Circle",
}


class FakeRenderer:
    def __init__(self, token: str = TOKEN) -> None:
        self.token = token
        self.jobs: dict[str, dict] = {}
        self.keys: dict[str, str] = {}
        self.submissions: list[dict] = []
        self.deleted: list[str] = []
        self.lock = threading.Lock()
        self.proceed = threading.Event()
        self.proceed.set()
        self.tamper: str | None = None
        self.outcome = "succeeded"
        self.compiler: str | None = None
        self.delete_conflicts = 0  # DELETE answers 409 this many times, as while the renderer stops Manim.
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _reply(self, status: int, payload=None, *, body: bytes | None = None, content_type="application/json"):
                data = body if body is not None else (b"" if payload is None else json.dumps(payload).encode())
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _route(self, method: str) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                if self.headers.get("Authorization") != f"Bearer {fake.token}":
                    return self._reply(401, {"detail": "Authentication is required."})
                parts = self.path.strip("/").split("/")
                with fake.lock:
                    return fake.handle(self, method, parts, body)

            def do_GET(self) -> None:
                self._route("GET")

            def do_POST(self) -> None:
                self._route("POST")

            def do_DELETE(self) -> None:
                self._route("DELETE")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _job(self, job: dict) -> dict:
        return {"id": job["id"], "status": job["status"], "stage": job["stage"], "message": job["message"],
                "createdAt": job["created"], "updatedAt": job["created"], "diagnostics": job.get("diagnostics", []),
                "attempt": 1 if job["status"] != "queued" else None}

    def _manifest(self, job: dict) -> dict:
        payload, export = job["payload"], job["export"]
        analysis = migrate_editor_scene(NodeGraph.model_validate(payload["graph"]),
                                        [TimelineEvent.model_validate(event) for event in payload["timeline"]],
                                        SceneConfig.model_validate(payload["scene"]),
                                        project_id=payload.get("projectId"), scene_id=payload.get("sceneId"))
        compiled = compile_analysis(analysis, production_export=export)
        profile = compiled.render_profile.model_dump(by_alias=True)
        return {
            "jobId": job["id"], "projectId": payload.get("projectId"), "sceneId": payload.get("sceneId"),
            "identity": {
                "irDigest": "0" * 64 if self.tamper == "identity" else compiled.ir_digest,
                "sourceHash": hashlib.sha256(compiled.code.encode()).hexdigest(),
                "compilerVersion": compiled.compiler_version, "renderProfile": profile,
                "environment": {"fingerprint": "f" * 64, "engineVersion": "0.21.0", "dependencies": {},
                                "resources": {}, "cacheable": True, "findings": []}},
            "startedAt": job["created"], "completedAt": job["created"], "artifact": f"/srv/{job['id']}/output.mp4",
            "verification": {"sha256": "1" * 64 if self.tamper == "sha" else hashlib.sha256(VIDEO).hexdigest(),
                             "sizeBytes": len(VIDEO), "codec": "h264",
                             "width": 1920 if profile["quality"] == "production" else 854,
                             "height": 1080 if profile["quality"] == "production" else 480,
                             "frameRate": "30/1", "duration": 1.0},
            "environmentStable": True,
        }

    def handle(self, request, method: str, parts: list[str], body) -> None:
        reply = request._reply
        if parts == ["api", "renderer", "identity"] and method == "GET":
            return reply(200, {"role": "renderer", "compilerVersion": self.compiler or compiler_version(),
                               "manimCE": "0.21.0", "sandbox": "container"})
        if parts == ["api", "graphs", "preview-frame"] and method == "POST":
            return reply(200, body=PNG, content_type="image/png")
        if parts == ["api", "renders"] and method == "POST":
            key = request.headers.get("Idempotency-Key")
            self.submissions.append({"key": key, "body": body, "export": request.headers.get("X-Manim-Studio-Export")})
            if key in self.keys:
                return reply(202, self._job(self.jobs[self.keys[key]]))
            job_id = str(uuid4())
            self.keys[key] = job_id
            self.jobs[job_id] = {"id": job_id, "status": "queued", "stage": "queued", "polls": 0, "payload": body,
                                 "message": "Next in line for the render worker.", "created": datetime.now(UTC).isoformat(),
                                 "export": request.headers.get("X-Manim-Studio-Export") == "production"}
            return reply(202, self._job(self.jobs[job_id]))
        if len(parts) < 3 or parts[:2] != ["api", "renders"] or parts[2] not in self.jobs:
            return reply(404, {"detail": "Render job not found"})
        job = self.jobs[parts[2]]
        tail = parts[3:]
        if method == "GET" and not tail:
            if job["status"] in {"queued", "running"}:
                job["polls"] += 1
                if job["polls"] == 1:
                    job.update(status="running", stage="running", message="ManimCE is rendering the scene.")
                elif job["polls"] >= 3 and self.proceed.is_set():
                    if self.outcome == "failed":
                        job.update(status="failed", stage="failed", message="ManimCE exited with code 1.",
                                   diagnostics=[{"code": "render.runtime", "message": "Manim reported ValueError.",
                                                 "nodeId": "circle"}])
                    else:
                        job.update(status="succeeded", stage="completed", message="Render completed.")
            return reply(200, self._job(job))
        if method == "POST" and tail == ["cancel"]:
            if job["status"] in {"queued", "running"}:
                job.update(status="cancelled", stage="cancelled", message="Cancellation requested.")
            return reply(200, self._job(job))
        if method == "DELETE" and not tail:
            if self.delete_conflicts > 0:
                self.delete_conflicts -= 1
                return reply(409, {"detail": "Cancel this render and wait for it to stop before deleting it."})
            if job["status"] in {"queued", "running"}:
                return reply(409, {"detail": "Cancel this render and wait for it to stop before deleting it."})
            del self.jobs[job["id"]]
            self.deleted.append(job["id"])
            return reply(204)
        if method == "GET" and tail == ["logs"]:
            return reply(200, {"logs": "Fake renderer log line.\n"})
        if method == "GET" and tail == ["manifest"]:
            if job["status"] != "succeeded":
                return reply(409, {"detail": "This job has no completed artifact manifest"})
            return reply(200, self._manifest(job))
        if method == "GET" and tail == ["artifacts"]:
            return reply(200, body=VIDEO, content_type="video/mp4")
        return reply(404, {"detail": "Not found"})


def _no_processes(*args, **kwargs):
    raise AssertionError(f"Remote mode must not start a process on this machine: {args[:1]}")


class RemoteRenderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(dispose_engines)  # Close pooled SQLite handles after workers stop, before removing the DB.
        self.renderer = FakeRenderer()
        self.addCleanup(self.renderer.stop)
        token_file = Path(self.temp_dir.name) / "renderer.token"
        token_file.write_text(TOKEN + "\n", encoding="utf-8")
        environment = patch.dict(os.environ, {
            "MANIM_STUDIO_DATA_DIR": self.temp_dir.name, "MANIM_STUDIO_RENDER_QUEUE": "remote",
            "MANIM_STUDIO_RENDERER_URL": self.renderer.url, "MANIM_STUDIO_RENDERER_TOKEN_FILE": str(token_file),
            "MANIM_STUDIO_RENDERER_NAME": "test-renderer", "MANIM_STUDIO_RENDERER_POLL_SECONDS": "0.05",
            "MANIM_STUDIO_RENDERER_OFFLINE_SECONDS": "1"})
        environment.start()
        self.addCleanup(environment.stop)
        remote_renderer.forget_status()
        self.addCleanup(remote_renderer.forget_status)
        self.manager = RenderManager(queue_mode="remote")
        self.addCleanup(self.manager.executor.shutdown, wait=True, cancel_futures=True)
        manager_patch = patch("app.api_support.render_manager", self.manager)
        manager_patch.start()
        self.addCleanup(manager_patch.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def render(self, scene: dict | None = None) -> str:
        response = self.client.post("/api/renders", json={**SCENE, "scene": scene or {}},
                                    headers={"Idempotency-Key": str(uuid4())})
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()["id"]

    def wait(self, job_id: str, statuses: set[str], timeout: float = 15) -> dict:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.client.get(f"/api/renders/{job_id}").json()
            if job["status"] in statuses:
                return job
            time.sleep(0.03)
        self.fail(f"Render {job_id} did not reach {statuses}: {job}")

    def metadata(self, job_id: str) -> dict:
        with session_scope() as session:
            return dict(session.get(RenderJobRecord, job_id).request_data)

    def test_renders_remotely_and_keeps_the_verified_mp4_and_manifest_locally(self) -> None:
        with patch.object(subprocess, "Popen", side_effect=_no_processes), \
             patch.object(subprocess, "run", side_effect=_no_processes):
            job_id = self.render()
            seen = set()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                job = self.client.get(f"/api/renders/{job_id}").json()
                seen.add((job["status"], job["stage"]))
                if job["status"] not in {"queued", "running"}:
                    break
                time.sleep(0.01)
            self.assertEqual(job["status"], "succeeded", job)
            self.assertTrue(any(status == "running" for status, _ in seen), seen)
            artifact = self.client.get(f"/api/renders/{job_id}/artifacts")
        self.assertEqual(artifact.status_code, 200)
        self.assertEqual(artifact.content, VIDEO)
        manifest = self.client.get(f"/api/renders/{job_id}/manifest").json()
        self.assertEqual(manifest["jobId"], job_id)
        self.assertEqual(manifest["verification"]["sha256"], hashlib.sha256(VIDEO).hexdigest())
        self.assertEqual(manifest["renderer"]["name"], "test-renderer")
        local_manifest = json.loads((self.manager.root / job_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(local_manifest["verification"]["sizeBytes"], len(VIDEO))
        self.assertEqual(manifest["identity"]["renderProfile"]["quality"], "preview")
        logs = self.client.get(f"/api/renders/{job_id}/logs").json()["logs"]
        self.assertIn("Fake renderer log line.", logs)
        self.assertIn("matches the renderer's manifest", logs)
        remote_id = self.metadata(job_id)["remoteJobId"]
        self.assertEqual(self.renderer.deleted, [remote_id])
        self.assertEqual([item["key"] for item in self.renderer.submissions], [f"studio-{job_id}"])
        self.assertNotIn("projectId", self.renderer.submissions[0]["body"])

    def test_final_1080p_exports_keep_their_quality(self) -> None:
        job_id = self.render({"quality": "production"})
        self.assertEqual(self.wait(job_id, {"succeeded", "failed"})["status"], "succeeded")
        manifest = self.client.get(f"/api/renders/{job_id}/manifest").json()
        self.assertEqual(manifest["identity"]["renderProfile"]["quality"], "production")
        self.assertEqual((manifest["verification"]["width"], manifest["verification"]["height"]), (1920, 1080))
        self.assertEqual(self.renderer.submissions[0]["body"]["scene"]["quality"], "production")

    def test_a_video_that_differs_from_its_manifest_is_refused(self) -> None:
        self.renderer.tamper = "sha"
        job_id = self.render()
        job = self.wait(job_id, {"succeeded", "failed"})
        self.assertEqual(job["status"], "failed")
        self.assertIn("does not match the renderer's manifest", job["message"])
        self.assertFalse((self.manager.root / job_id / "output.mp4").exists())
        self.assertFalse((self.manager.root / job_id / "output.mp4.part").exists())
        self.assertEqual(self.client.get(f"/api/renders/{job_id}/artifacts").status_code, 409)

    def test_a_video_of_a_different_scene_is_refused(self) -> None:
        self.renderer.tamper = "identity"
        job_id = self.render()
        job = self.wait(job_id, {"succeeded", "failed"})
        self.assertEqual(job["status"], "failed")
        self.assertIn("does not match this scene", job["message"])
        self.assertIn("same Manim Studio release", job["message"])

    def test_renderer_failures_keep_their_logs_and_block_diagnostics(self) -> None:
        self.renderer.outcome = "failed"
        job_id = self.render()
        job = self.wait(job_id, {"succeeded", "failed"})
        self.assertEqual(job["status"], "failed")
        self.assertIn("ManimCE exited with code 1.", job["message"])
        self.assertEqual(job["diagnostics"][0]["nodeId"], "circle")
        self.assertIn("Fake renderer log line.", self.client.get(f"/api/renders/{job_id}/logs").json()["logs"])

    def test_cancellation_stops_the_remote_render(self) -> None:
        self.renderer.proceed.clear()
        job_id = self.render()
        self.wait(job_id, {"running"})
        self.renderer.delete_conflicts = 2  # The renderer is still stopping Manim for a moment.
        cancelled = self.client.post(f"/api/renders/{job_id}/cancel")
        self.assertEqual(cancelled.json()["status"], "cancelled")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and self.metadata(job_id).get("remoteCancelPending") is not False:
            time.sleep(0.05)
        remote_id = self.metadata(job_id)["remoteJobId"]
        self.assertFalse(self.metadata(job_id)["remoteCancelPending"])
        self.assertIn(remote_id, self.renderer.deleted)
        self.assertEqual(self.client.get(f"/api/renders/{job_id}").json()["status"], "cancelled")

    def test_an_editor_restart_resumes_following_the_remote_render(self) -> None:
        self.renderer.proceed.clear()
        crashed = self.manager
        runner = crashed.remote

        def submit_then_stop(job_id, active):  # The editor closes right after the renderer accepted the job.
            runner._submit(job_id, runner.client_factory(), runner._record(job_id)[2], active)

        with patch.object(runner, "run", side_effect=submit_then_stop):
            job_id = self.render()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and (job_id in crashed.active or "remoteJobId" not in self.metadata(job_id)):
                time.sleep(0.05)
        self.assertIn("remoteJobId", self.metadata(job_id))
        self.assertEqual(self.client.get(f"/api/renders/{job_id}").json()["status"], "queued")
        restarted = RenderManager(queue_mode="remote")
        self.addCleanup(restarted.executor.shutdown, wait=True, cancel_futures=True)
        self.renderer.proceed.set()
        with patch("app.api_support.render_manager", restarted):
            restarted.recover_queued()
            self.assertEqual(self.wait(job_id, {"succeeded", "failed"})["status"], "succeeded")
            self.assertEqual(self.client.get(f"/api/renders/{job_id}/artifacts").content, VIDEO)
        self.assertEqual(len(self.renderer.submissions), 1)

    def test_a_cancel_made_while_the_renderer_was_away_is_delivered_after_a_restart(self) -> None:
        self.renderer.proceed.clear()
        job_id = self.render()
        self.wait(job_id, {"running"})
        remote_id = self.metadata(job_id)["remoteJobId"]
        with patch.object(self.manager.remote, "_forward_cancel",
                          side_effect=lambda *args: self.manager.remote._defer_cancel(job_id, "offline")):
            self.client.post(f"/api/renders/{job_id}/cancel")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and job_id in self.manager.active:
                time.sleep(0.05)
        self.assertTrue(self.metadata(job_id)["remoteCancelPending"])
        with session_scope() as session:  # The retry time has passed.
            record = session.get(RenderJobRecord, job_id)
            record.request_data = {**record.request_data, "remoteCancelRetryAt": None}
        restarted = RenderManager(queue_mode="remote")
        self.addCleanup(restarted.executor.shutdown, wait=True, cancel_futures=True)
        restarted.recover_queued()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and remote_id not in self.renderer.deleted:
            time.sleep(0.05)
        self.assertIn(remote_id, self.renderer.deleted)
        while time.monotonic() < deadline and self.metadata(job_id)["remoteCancelPending"]:
            time.sleep(0.05)  # The renderer has deleted the job a moment before the editor notes it.
        self.assertFalse(self.metadata(job_id)["remoteCancelPending"])

    def cancel_while_away(self) -> tuple[str, str]:
        """A running remote job that was cancelled here, while the renderer could not be told."""
        self.renderer.proceed.clear()
        job_id = self.render()
        self.wait(job_id, {"running"})
        with patch.object(self.manager.remote, "_forward_cancel",
                          side_effect=lambda *args: self.manager.remote._defer_cancel(job_id, "offline")):
            self.client.post(f"/api/renders/{job_id}/cancel")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and job_id in self.manager.active:
                time.sleep(0.05)
        self.assertTrue(self.metadata(job_id)["remoteCancelPending"])
        self.change(job_id, remoteCancelRetryAt=None)
        return job_id, self.metadata(job_id)["remoteJobId"]

    def change(self, job_id: str, **metadata) -> None:
        with session_scope() as session:
            record = session.get(RenderJobRecord, job_id)
            record.request_data = {**record.request_data, **metadata}

    def sweep(self, manager: RenderManager) -> None:
        """One pass of the recovery loop, and the end of what it started."""
        manager.recover_queued()
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and manager.active:
            time.sleep(0.05)
        self.assertFalse(manager.active)

    def test_a_pending_cancel_is_delivered_after_switching_to_local_rendering(self) -> None:
        job_id, remote_id = self.cancel_while_away()
        local = RenderManager(queue_mode="local", max_workers=1)
        self.addCleanup(local.shutdown, wait=True)
        self.sweep(local)
        self.assertIn(remote_id, self.renderer.deleted)
        self.assertFalse(self.metadata(job_id)["remoteCancelPending"])
        with patch.object(local, "_submit_local") as submit:  # Delivered once is enough.
            local.recover_queued()
        submit.assert_not_called()

    def test_local_renders_go_before_a_pending_cancel(self) -> None:
        self.cancel_while_away()
        local = RenderManager(queue_mode="local", max_workers=1)
        self.addCleanup(local.shutdown, wait=True)
        local.active["busy"] = object()
        with patch.object(local, "_submit_local") as submit:
            local.recover_queued()
        submit.assert_not_called()
        local.active.clear()

    def test_a_pending_cancel_is_never_sent_to_another_renderer(self) -> None:
        job_id, remote_id = self.cancel_while_away()
        host = self.metadata(job_id)["rendererHost"]
        self.change(job_id, rendererHost="100.64.0.9:8000", remoteCancelAttempts=0)
        local = RenderManager(queue_mode="local", max_workers=1)
        self.addCleanup(local.shutdown, wait=True)
        self.sweep(local)
        self.assertNotIn(remote_id, self.renderer.deleted)
        self.assertTrue(self.metadata(job_id)["remoteCancelPending"])
        self.assertIn("100.64.0.9:8000 will be told to stop when you connect to it again",
                      self.client.get(f"/api/renders/{job_id}").json()["message"])
        self.change(job_id, rendererHost=host, remoteCancelRetryAt=None)
        self.sweep(local)
        self.assertIn(remote_id, self.renderer.deleted)

    def test_an_unreachable_renderer_is_asked_less_and_less_often(self) -> None:
        job_id, _ = self.cancel_while_away()
        self.change(job_id, remoteCancelAttempts=0)
        waits = []
        for _ in range(6):
            before = time.time()
            self.manager.remote._defer_cancel(job_id, "offline")
            waits.append(round(datetime.fromisoformat(self.metadata(job_id)["remoteCancelRetryAt"]).timestamp() - before))
        self.assertEqual(waits, [30, 60, 120, 240, 300, 300])
        logs = self.client.get(f"/api/renders/{job_id}/logs").json()["logs"]
        self.assertLessEqual(logs.count("Could not tell the renderer to stop yet"), 2)

    def test_an_offline_renderer_is_explained_and_editing_still_works(self) -> None:
        self.renderer.stop()
        status = self.client.get("/api/renderer").json()
        self.assertEqual((status["mode"], status["online"], status["available"]), ("remote", False, False))
        self.assertIn("Cannot reach your renderer", status["detail"])
        self.assertIn("Fast geometry still work", status["detail"])
        refused = self.client.post("/api/renders", json=SCENE)
        self.assertEqual(refused.status_code, 503)
        self.assertIn("Cannot reach your renderer", refused.json()["detail"])
        frame = self.client.post("/api/graphs/preview-frame", json={"graph": SCENE["graph"], "timeline": SCENE["timeline"], "time": 0.5})
        self.assertEqual(frame.status_code, 503)
        compiled = self.client.post("/api/graphs/compile", json={"graph": SCENE["graph"], "timeline": SCENE["timeline"]})
        self.assertEqual(compiled.status_code, 200, compiled.text)
        evaluated = self.client.post("/api/graphs/evaluate", json={**{k: SCENE[k] for k in ("graph", "timeline")}, "time": 0.5})
        self.assertEqual(evaluated.status_code, 200, evaluated.text)
        project = self.client.post("/api/projects", json={"name": "Offline edit", "graph": SCENE["graph"],
                                                          "timeline": SCENE["timeline"]})
        self.assertIn(project.status_code, {200, 201}, project.text)

    def test_a_render_queued_while_the_renderer_drops_out_fails_with_the_reason(self) -> None:
        with patch("app.routers.renders.require_available_renderer"):
            self.renderer.stop()
            job_id = self.render()
        job = self.wait(job_id, {"failed", "succeeded"})
        self.assertEqual(job["status"], "failed")
        self.assertIn("The render did not start", job["message"])
        self.assertIn("Cannot reach your renderer", job["message"])

    def test_still_frames_come_from_the_renderer(self) -> None:
        with patch.object(subprocess, "Popen", side_effect=_no_processes), \
             patch.object(subprocess, "run", side_effect=_no_processes):
            frame = self.client.post("/api/graphs/preview-frame", json={"graph": SCENE["graph"], "timeline": SCENE["timeline"], "time": 0.5})
        self.assertEqual(frame.status_code, 200, frame.text)
        self.assertEqual(frame.content, PNG)

    def test_status_reports_a_different_release_and_a_refused_token(self) -> None:
        status = self.client.get("/api/renderer").json()
        self.assertEqual((status["online"], status["available"], status["name"]), (True, True, "test-renderer"))
        self.renderer.compiler = "m2m.compiler.v1+older"
        remote_renderer.forget_status()
        status = self.client.get("/api/renderer").json()
        self.assertEqual((status["online"], status["available"], status["compatible"]), (True, False, False))
        self.assertIn("different Manim Studio release", status["detail"])
        self.assertEqual(self.client.post("/api/renders", json=SCENE).status_code, 503)
        self.renderer.compiler = None
        self.renderer.token = "another-token-" + "y" * 30
        remote_renderer.forget_status()
        status = self.client.get("/api/renderer").json()
        self.assertIn("refused this editor's token", status["detail"])
        self.assertNotIn(TOKEN, json.dumps(status))


class RendererConfigurationTests(unittest.TestCase):
    def test_only_private_renderer_addresses_are_accepted(self) -> None:
        for allowed, normalized in (("http://100.101.102.103:8000/", "http://100.101.102.103:8000"),
                                    ("http://127.0.0.1:8765", "http://127.0.0.1:8765"),
                                    ("https://renderer.tail1234.ts.net", "https://renderer.tail1234.ts.net"),
                                    ("http://[fd7a:115c:a1e0::1]:8000", "http://[fd7a:115c:a1e0::1]:8000")):
            self.assertEqual(validate_renderer_url(allowed), normalized)
        for refused in ("http://192.168.1.20:8000", "http://example.com", "https://example.com",
                        "http://100.200.1.1:8000", "http://renderer.tail1234.ts.net", "ftp://100.101.102.103",
                        "http://user:secret@127.0.0.1:8000", "http://127.0.0.1:8000/api", "http://8.8.8.8"):
            with self.assertRaises(ValueError, msg=refused):
                validate_renderer_url(refused)

    def test_token_files_must_hold_one_strong_token_and_errors_never_echo_it(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "token"
            path.write_text("short-secret-value", encoding="utf-8")
            with self.assertRaises(RendererUnavailable) as raised:
                read_token(path)
            self.assertNotIn("short-secret-value", str(raised.exception))
            path.write_text(TOKEN, encoding="utf-8")
            self.assertEqual(read_token(path), TOKEN)
            with patch.dict(os.environ, {"MANIM_STUDIO_RENDERER_URL": "http://127.0.0.1:9",
                                         "MANIM_STUDIO_RENDERER_TOKEN_FILE": str(path)}):
                config = remote_renderer.RendererConfig.from_environment()
            self.assertNotIn(TOKEN, repr(config))

    def test_an_unconfigured_editor_explains_how_to_connect_a_renderer(self) -> None:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                "MANIM_STUDIO_DATA_DIR": directory, "MANIM_STUDIO_RENDER_QUEUE": "remote",
                "MANIM_STUDIO_RENDERER_URL": "", "MANIM_STUDIO_RENDERER_TOKEN_FILE": ""}):
            remote_renderer.forget_status()
            try:
                status = TestClient(app).get("/api/renderer").json()
            finally:
                remote_renderer.forget_status()
        self.assertEqual((status["configured"], status["available"]), (False, False))
        self.assertIn("No renderer is connected yet", status["detail"])


class RendererRoleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.addCleanup(dispose_engines)
        environment = patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": self.temp_dir.name, "MANIM_STUDIO_ROLE": "renderer"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_renderer_exposes_only_the_render_protocol_behind_its_token(self) -> None:
        self.assertTrue(renderer_route_allowed("POST", "/api/renders"))
        self.assertTrue(renderer_route_allowed("GET", f"/api/renders/{uuid4()}/artifacts"))
        for method, path in (("GET", "/api/projects"), ("POST", "/api/ai/proposals"), ("GET", "/"),
                             ("POST", "/api/session/login"), ("GET", "/api/renders/../projects"),
                             ("GET", "/api/renderer")):
            self.assertFalse(renderer_route_allowed(method, path), (method, path))
        with patch.dict(os.environ, {"MANIM_STUDIO_API_TOKEN": "too-short"}), self.assertRaises(RuntimeError):
            check_renderer_configuration()
        with patch.dict(os.environ, {"MANIM_STUDIO_API_TOKEN": TOKEN}):
            client = TestClient(HostedControls(RendererGate(app), token=TOKEN))
            self.assertEqual(client.get("/api/health").status_code, 200)
            self.assertEqual(client.get("/api/renderer/identity").status_code, 401)
            self.assertEqual(client.get("/api/projects").status_code, 401)
            authorized = {"Authorization": f"Bearer {TOKEN}"}
            self.assertEqual(client.get("/api/projects", headers=authorized).status_code, 404)
            self.assertEqual(client.get("/", headers=authorized).status_code, 404)
            identity = client.get("/api/renderer/identity", headers=authorized).json()
        self.assertEqual((identity["role"], identity["compilerVersion"]), ("renderer", compiler_version()))

    def test_the_renderer_compiles_with_the_editors_project_identity(self) -> None:
        manager = RenderManager(queue_mode="celery")
        project_id = str(uuid4())
        body = {**SCENE, "projectId": project_id, "scene": {"quality": "production"}}
        with patch("app.api_support.render_manager", manager), patch("app.celery_app.celery_app.send_task"):
            client = TestClient(app)
            self.assertEqual(client.post("/api/renders", json=body).status_code, 422)  # An Idempotency-Key is required.
            key = {"Idempotency-Key": f"studio-{uuid4()}"}
            first = client.post("/api/renders", json=body, headers=key)
            self.assertEqual(first.status_code, 202, first.text)
            self.assertEqual(client.post("/api/renders", json=body, headers=key).json()["id"], first.json()["id"])
            exported = client.post("/api/renders", json=body, headers={"Idempotency-Key": f"studio-{uuid4()}",
                                                                      "X-Manim-Studio-Export": "production"})
            self.assertEqual(exported.status_code, 202, exported.text)
        with session_scope() as session:
            stored = session.get(RenderJobRecord, first.json()["id"])
            metadata, owner_project = dict(stored.request_data), stored.project_id
            exported_metadata = dict(session.get(RenderJobRecord, exported.json()["id"]).request_data)
        editor = compile_analysis(migrate_editor_scene(
            NodeGraph.model_validate(SCENE["graph"]), [TimelineEvent.model_validate(SCENE["timeline"][0])],
            SceneConfig(quality="production"), project_id=project_id, scene_id=SCENE["sceneId"]))
        self.assertIsNone(owner_project)  # The renderer stores no projects.
        self.assertEqual(metadata["irDigest"], editor.ir_digest)
        self.assertEqual(metadata["irProjectId"], project_id)
        self.assertEqual(metadata["renderProfile"], editor.render_profile.model_dump(by_alias=True))
        self.assertTrue(exported_metadata["productionExport"])
        self.assertEqual((exported_metadata["renderProfile"]["pixelWidth"], exported_metadata["renderProfile"]["pixelHeight"]),
                         (1920, 1080))


class RemoteEditorDocsTests(unittest.TestCase):
    """An editor that renders remotely never imports Manim, even for its documentation search records."""

    def test_remote_editors_read_cached_manim_docs_and_never_import_manim(self) -> None:
        from app.registry import COMPONENTS
        from app.retrieval import docs_loader

        sample = [{"id": "manim-api:0.21.0:geometry.circle:Circle:0", "kind": "api_class", "title": "Circle()",
                   "text": "Circle docs.", "component_ids": ["geometry.circle"], "tags": ["circle"],
                   "source_title": "ManimCE installed API (0.21.0): Circle", "source_url": "package://manim/Circle",
                   "source_version": "0.21.0", "retrieved_at": "2026-12-08", "supported_manim_versions": ["0.21.0"]}]
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory) / "api-docs.json"
            cache.write_text(json.dumps({"manimVersion": "0.21.0", "records": sample,
                                         "components": docs_loader._components_fingerprint(COMPONENTS)}), encoding="utf-8")
            with patch.object(docs_loader.importlib, "import_module", side_effect=AssertionError("imported Manim")), \
                 patch.object(docs_loader, "_installed_version", return_value="0.21.0"):
                with patch.dict(os.environ, {"MANIM_STUDIO_RENDER_QUEUE": "remote", "MANIM_STUDIO_API_DOCS_CACHE": ""}):
                    self.assertEqual(docs_loader.load_installed_api_records(), [])
                with patch.dict(os.environ, {"MANIM_STUDIO_RENDER_QUEUE": "remote", "MANIM_STUDIO_API_DOCS_CACHE": str(cache)}):
                    records = docs_loader.load_installed_api_records()
                    self.assertEqual(records[0]["component_ids"], ("geometry.circle",))
                with patch.object(docs_loader, "_installed_version", return_value="0.22.0"), \
                     patch.dict(os.environ, {"MANIM_STUDIO_RENDER_QUEUE": "remote", "MANIM_STUDIO_API_DOCS_CACHE": str(cache)}):
                    self.assertEqual(docs_loader.load_installed_api_records(), [])  # A cache for another version is ignored.


def test_source_digests_ignore_line_endings_so_editor_and_renderer_agree(tmp_path: Path) -> None:
    from app.render_identity import source_digest
    from app.resource_fingerprints import content_hash

    lf, crlf = tmp_path / "lf.py", tmp_path / "crlf.py"
    lf.write_bytes(b"x = 1\ny = 2\n")
    crlf.write_bytes(b"x = 1\r\ny = 2\r\n")
    assert source_digest(lf) == source_digest(crlf) == content_hash(lf)
