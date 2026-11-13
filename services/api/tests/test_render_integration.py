from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe") and importlib.util.find_spec("manim"),
                     "ManimCE, FFmpeg, and ffprobe are required for the render integration test")
class RenderIntegrationTests(unittest.TestCase):
    def test_api_restart_recovers_saved_render_before_dispatch(self) -> None:
        from app.rendering import RenderManager

        body = {"graph": {
            "nodes": [{"id": "circle", "componentId": "geometry.circle"},
                      {"id": "show", "componentId": "animation.fade_in"}],
            "edges": [{"id": "reveal", "source": "circle", "target": "show"}],
        }, "timeline": [{"nodeId": "show", "start": 0, "duration": .5}],
            "scene": {"pixelWidth": 320, "pixelHeight": 180, "frameRate": 12}}
        headers = {"Idempotency-Key": "recovered-render-example"}
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            interrupted = RenderManager(queue_mode="local")
            with patch("app.api_support.render_manager", interrupted), patch.object(interrupted, "_submit_local"), TestClient(app) as client:
                queued = client.post("/api/renders", json=body, headers=headers)
                self.assertEqual(queued.status_code, 202, queued.text)
                self.assertEqual(queued.json()["stage"], "queued")
                job_id = queued.json()["id"]
                self.assertEqual(interrupted.get(job_id).status, "queued")
                self.assertTrue((Path(data_dir) / "renders" / job_id / "scene.py").is_file())

            recovered = RenderManager(queue_mode="local")
            observed = []
            set_status = recovered._set_status

            def record_stage(*args, **kwargs):
                job = set_status(*args, **kwargs)
                if job is not None:
                    observed.append((job.stage, job.has_manifest))
                return job

            with patch("app.api_support.render_manager", recovered), patch.object(recovered, "_set_status", side_effect=record_stage), TestClient(app) as client:
                replayed = client.post("/api/renders", json=body, headers=headers)
                self.assertEqual(replayed.status_code, 202, replayed.text)
                self.assertEqual(replayed.json()["id"], job_id)
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(.5)
                self.assertEqual(job["status"], "succeeded", client.get(job["logsUrl"]).json())
                self.assertEqual((job["stage"], job["attempt"]), ("completed", 1))
                manifest = client.get(job["manifestUrl"]).json()
                download = client.get(job["artifactUrl"])
                self.assertEqual(download.status_code, 200)
                self.assertTrue(manifest["verification"]["decoded"])
                self.assertEqual(manifest["verification"]["sha256"], hashlib.sha256(download.content).hexdigest())
            recovered.executor.shutdown()
            self.assertEqual(observed, [("running", False), ("encoding", False), ("verifying", False), ("completed", True)])
            self.assertEqual([entry.name for entry in (Path(data_dir) / "renders").iterdir()], [job_id])

    def test_hard_exit_during_native_execution_recovers_the_same_job(self) -> None:
        from app.db import session_scope
        from app.models import RenderJobRecord
        from app.rendering import RenderManager

        body = {"graph": {
            "nodes": [{"id": "dot", "componentId": "geometry.dot"},
                      {"id": "draw", "componentId": "animation.create"}],
            "edges": [{"id": "target", "source": "dot", "target": "draw"}],
        }, "timeline": [{"nodeId": "draw", "start": 0, "duration": .5}],
            "scene": {"pixelWidth": 320, "pixelHeight": 180, "frameRate": 12}}
        headers = {"Idempotency-Key": "interrupted-render-example"}
        interrupted_worker = """
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from app.main import app, render_manager

def hold_renderer(command, job_dir, media_dir, digest, profile):
    script = 'from pathlib import Path; import time; Path("native-live").touch(); time.sleep(45)'
    return [sys.executable, '-c', script]

render_manager._frame_capture_command = hold_renderer
body, headers = json.loads(sys.argv[1])
# The first subprocess is a checkpoint fixture. The real retry fingerprints its environment.
with patch('app.rendering.render_identity', return_value=SimpleNamespace(ir_digest=None, render_profile={})), TestClient(app) as client:
    response = client.post('/api/renders', json=body, headers=headers)
    response.raise_for_status()
    job_id = response.json()['id']
    ready = render_manager.root / job_id / 'native-live'
    deadline = time.monotonic() + 45
    while not ready.is_file() and time.monotonic() < deadline:
        time.sleep(.1)
    assert ready.is_file(), 'The renderer did not reach its live checkpoint'
    print(job_id, flush=True)
    os._exit(37)
"""
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            environment = {**os.environ, "MANIM_STUDIO_RENDER_QUEUE": "local"}
            result = subprocess.run([sys.executable, "-c", interrupted_worker, json.dumps([body, headers])],
                cwd=Path(__file__).resolve().parents[1], env=environment, capture_output=True, text=True, timeout=65)
            self.assertEqual(result.returncode, 37, result.stdout + result.stderr)
            job_id = result.stdout.strip().splitlines()[-1]
            recovered = RenderManager(queue_mode="local")
            self.assertEqual(recovered.get(job_id).status, "running")
            with patch("app.api_support.render_manager", recovered), TestClient(app) as client:
                replay = client.post("/api/renders", json=body, headers=headers)
                self.assertEqual(replay.status_code, 202, replay.text)
                self.assertEqual(replay.json()["id"], job_id)
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(.5)
                log = client.get(job["logsUrl"]).json()["logs"]
                self.assertEqual(job["status"], "succeeded", log)
                self.assertIn("stopped the native renderer after its worker disconnected", log)
                self.assertLess(log.index("stopped the native renderer"), log.index("renderer, attempt 2"))
                manifest = client.get(job["manifestUrl"]).json()
                download = client.get(job["artifactUrl"])
                self.assertEqual(download.status_code, 200)
                self.assertTrue(manifest["verification"]["decoded"])
                self.assertEqual(manifest["verification"]["sha256"], hashlib.sha256(download.content).hexdigest())
            with session_scope() as session:
                self.assertEqual(session.get(RenderJobRecord, job_id).request_data["renderAttempts"], 2)
            self.assertEqual({path.name for path in (recovered.root / job_id).glob("media-*")}, {"media-1", "media-2"})

    def test_manifest_matches_decoded_artifact_and_native_preview_reuses_verified_content(self) -> None:
        from app.main import render_manager
        from app.telemetry import logger

        body = {"graph": {
            "nodes": [{"id": "circle", "componentId": "geometry.circle"},
                      {"id": "show", "componentId": "animation.fade_in"}],
            "edges": [{"id": "reveal", "source": "circle", "target": "show"}],
        }, "timeline": [{"nodeId": "show", "start": 0, "duration": .5}],
            "scene": {"quality": "preview", "pixelWidth": 320, "pixelHeight": 180, "frameRate": 12}}
        with (tempfile.TemporaryDirectory() as data_dir,
              patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}),
              self.assertLogs(logger, level="INFO") as captured,
              TestClient(app) as client):
            queued = client.post("/api/renders", json={**body, "sceneId": "verified-scene", "revision": "revision-1"})
            self.assertEqual(queued.status_code, 202, queued.text)
            job_id = queued.json()["id"]
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                job = client.get(f"/api/renders/{job_id}").json()
                if job["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(.5)
            self.assertEqual(job["status"], "succeeded", client.get(f"/api/renders/{job_id}/logs").json())
            manifest_response = client.get(job["manifestUrl"])
            self.assertEqual(manifest_response.status_code, 200, manifest_response.text)
            manifest = manifest_response.json()
            artifact = client.get(job["artifactUrl"]).content
            self.assertEqual(manifest["verification"]["sha256"], hashlib.sha256(artifact).hexdigest())
            self.assertEqual(manifest["sceneId"], "verified-scene")
            self.assertEqual(manifest["revision"], "revision-1")
            self.assertEqual(manifest["verification"]["width"], 320)
            self.assertEqual(manifest["verification"]["frameRate"], "12/1")
            self.assertTrue(manifest["verification"]["decoded"])
            normalized = client.post("/api/graphs/ir", json={**body, "sceneId": "verified-scene"}).json()
            self.assertEqual(manifest["identity"]["irDigest"], normalized["digest"])
            visual = manifest["visualReport"]
            self.assertEqual(job["visualStatus"], "complete", visual)
            self.assertEqual(visual["irDigest"], normalized["digest"])
            self.assertEqual(visual["findings"], [])
            self.assertLess(visual["samples"][0]["foregroundFraction"], .00035)
            self.assertGreater(visual["samples"][-1]["foregroundFraction"], .001)
            self.assertIn("scene_end", visual["samples"][-1]["reasons"])

            with patch.object(render_manager, "_render_preview_video", wraps=render_manager._render_preview_video) as render:
                first = client.post("/api/graphs/preview-frame", json={**body, "time": .1})
                second = client.post("/api/graphs/preview-frame", json={**body, "time": .4})
                self.assertEqual(first.status_code, 200, first.text if first.status_code != 200 else "")
                self.assertEqual(second.status_code, 200, second.text if second.status_code != 200 else "")
                self.assertNotEqual(first.content, second.content)
                self.assertEqual(render.call_count, 1)
                cached, = (Path(data_dir) / "previews").glob("*/output-*.mp4")
                cached.write_bytes(b"corrupted")
                repaired = client.post("/api/graphs/preview-frame", json={**body, "time": .4})
                self.assertEqual(repaired.status_code, 200, repaired.text if repaired.status_code != 200 else "")
                self.assertEqual(repaired.content, second.content)
                self.assertEqual(render.call_count, 2)
                native_log = next((Path(data_dir) / "previews").glob("*/native/render.log")).read_text(encoding="utf-8")
                self.assertIn("Using cached data", native_log)
        records = [json.loads(record.getMessage()) for record in captured.records]
        job_records = [record for record in records if record.get("job_id") == job_id]
        linked, = [record for record in job_records if record["event"] == "render_link"]
        self.assertEqual(linked["request_id"], queued.headers["x-request-id"])
        started, = [record for record in job_records if record["event"] == "render_started"]
        finished, = [record for record in job_records if record["event"] == "render_finished"]
        self.assertGreaterEqual(started["queue_delay_ms"], 0)
        self.assertEqual((finished["attempt"], finished["outcome"]), (1, "succeeded"))
        self.assertGreater(finished["native_duration_ms"], 0)
        self.assertEqual({record["stage"] for record in job_records if record["event"] == "stage"},
                         {"artifact_verification", "visual_evaluation"})
        self.assertEqual([record["hit"] for record in records if record["event"] == "preview_cache"],
                         [False, True, False])
        self.assertNotIn("verified-scene", json.dumps(records))

    def test_visual_report_and_camera_block_repair_for_offscreen_geometry(self) -> None:
        body = {"graph": {
            "nodes": [{"id": "root", "componentId": "scene.create"},
                      {"id": "camera", "componentId": "scene.configure_camera", "parameters": {"frame_width": 8, "frame_height": 4.5}},
                      {"id": "dot", "componentId": "geometry.dot", "parameters": {"radius": .45}},
                      {"id": "move", "componentId": "animation.shift", "parameters": {"x": 8}},
                      {"id": "hold", "componentId": "animation.wait"}],
            "edges": [{"id": "camera-wire", "source": "root", "target": "camera", "sourceHandle": "scene", "targetHandle": "scene"},
                      {"id": "wire", "source": "dot", "target": "move"}],
        }, "timeline": [{"id": "motion", "nodeId": "move", "start": 0, "duration": 1},
                        {"id": "settled", "nodeId": "hold", "start": 1, "duration": .5}],
            "scene": {"pixelWidth": 320, "pixelHeight": 180, "frameRate": 12}}
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}), TestClient(app) as client:
            created = client.post("/api/projects", json={**body, "name": "Framing benchmark"})
            self.assertEqual(created.status_code, 201, created.text)
            project = created.json()
            project_id, scene_id = project["id"], project["activeSceneId"]
            body = {key: project[key] for key in ("graph", "timeline", "scene")}
            revisions_url = f"/api/projects/{project_id}/scenes/{scene_id}/revisions"

            def render(payload, *, revision="framing-example", candidate=False):
                queued = client.post("/api/renders", json={**payload, "sceneId": scene_id, "revision": revision,
                                                           "projectId": None if candidate else project_id})
                self.assertEqual(queued.status_code, 202, queued.text)
                job_id = queued.json()["id"]
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(.5)
                self.assertEqual(job["status"], "succeeded", client.get(f"/api/renders/{job_id}/logs").json())
                return job

            job = render(body)
            manifest = client.get(job["manifestUrl"]).json()
            report = manifest["visualReport"]
            self.assertEqual(job["visualStatus"], "findings", report)
            self.assertTrue(manifest["verification"]["decoded"])
            self.assertEqual(job["visualFindingCount"], len(report["findings"]))
            findings = {item["code"]: item for item in report["findings"]}
            self.assertEqual(findings["visual.frame_edge"]["evidence"], "pixels")
            self.assertEqual(findings["visual.possible_clipping"]["nodeId"], "dot")
            self.assertEqual(findings["visual.offscreen"]["evidence"], "estimated_geometry")
            self.assertGreater(findings["visual.offscreen"]["time"], findings["visual.possible_clipping"]["time"])
            self.assertNotIn("visual.unexpected_blank", findings)
            self.assertFalse({"visual.layout_shift", "visual.unexpected_scale", "visual.object_missing"} & findings.keys(), report)
            self.assertEqual({item["name"]: item["status"] for item in report["checks"]}["vision"], "not_run")
            self.assertEqual(client.get(job["artifactUrl"]).status_code, 200)

            framing = findings["visual.object_framing"]
            self.assertEqual(framing["evidence"], "native_layout")
            self.assertGreater(framing["boundsPx"][0], manifest["verification"]["width"])
            proposed = client.post(f"/api/renders/{job['id']}/visual-repair", json={**body,
                "projectId": project_id, "sceneId": scene_id, "sourceRevision": "framing-example",
                "findingIndex": report["findings"].index(framing)})
            self.assertEqual(proposed.status_code, 200, proposed.text)
            proposal = proposed.json()
            source = proposal["visualRepair"]
            self.assertEqual(source["strategy"], "viewport")
            self.assertEqual(source["baselineSamples"], report["samples"])
            operation, = proposal["patch"]["operations"]
            self.assertEqual((operation["op"], operation["node_id"]), ("update_parameters", "camera"))
            self.assertGreater(operation["parameters"]["frame_width"], 16)
            self.assertEqual([(event["id"], event["start"], event["duration"]) for event in proposal["timeline"]],
                             [(event["id"], event["start"], event["duration"]) for event in body["timeline"]])

            application = {**body, "projectId": project_id, "sceneId": scene_id, "patch": proposal["patch"]}
            commit = {"expectedUpdatedAt": project["updatedAt"], "patch": proposal["patch"]}
            apply_url = "/api/graph-patches/apply"
            for url, payload in ((apply_url, application), (revisions_url, commit)):
                rejected = client.post(url, json=payload)
                self.assertEqual(rejected.status_code, 422, rejected.text)
                self.assertIn("candidate", rejected.text)
            self.assertEqual(client.get(revisions_url).json(), [])
            wrong = {**proposal["patch"], "visualCandidateJobId": job["id"]}
            rejected = client.post(apply_url, json={**application, "patch": wrong})
            self.assertEqual(rejected.status_code, 422, rejected.text)

            candidate = render({key: proposal[key] for key in ("graph", "timeline", "scene")},
                               revision=source["candidateIrDigest"], candidate=True)
            checked = client.get(candidate["manifestUrl"]).json()
            self.assertTrue(checked["verification"]["decoded"])
            candidate_report = checked["visualReport"]
            self.assertEqual(candidate_report["irDigest"], source["candidateIrDigest"])
            self.assertEqual(candidate_report["findings"], [])
            measured_times = {sample["time"] for sample in report["samples"] if "dot" in sample["measuredObjectIds"]}
            framed_times = {sample["time"] for sample in candidate_report["samples"] if "dot" in sample["framedObjectIds"]}
            self.assertIn(framing["time"], measured_times)
            self.assertLessEqual(measured_times, framed_times)

            approved = {**proposal["patch"], "visualCandidateJobId": candidate["id"]}
            tampered = {**approved, "operations": [{**operation, "parameters": {**operation["parameters"], "frame_width": 28}}]}
            rejected = client.post(apply_url, json={**application, "patch": tampered})
            self.assertEqual(rejected.status_code, 422, rejected.text)
            self.assertIn("operations differ", rejected.text)
            applied = client.post(apply_url, json={**application, "patch": approved})
            self.assertEqual(applied.status_code, 200, applied.text)
            self.assertEqual(applied.json()["ir_digest"], proposal["ir_digest"])
            saved = client.post(revisions_url, json={**commit, "patch": approved})
            self.assertEqual(saved.status_code, 201, saved.text)
            revision, = client.get(revisions_url).json()
            self.assertEqual(revision["patch"]["visualCandidateJobId"], candidate["id"])
            self.assertEqual(revision["ir_digest"], proposal["ir_digest"])

    def test_visual_layout_reports_unplanned_changes_in_a_decoded_export(self) -> None:
        from app.compiler import compile_analysis

        body = {
            "graph": {
                "nodes": [{"id": "circle", "componentId": "geometry.circle"},
                          {"id": "dot", "componentId": "geometry.dot", "parameters": {"x": -2, "radius": .25}},
                          {"id": "square", "componentId": "geometry.square"},
                          *[{"id": f"show_{name}", "componentId": "animation.fade_in"} for name in ("circle", "dot", "square")],
                          {"id": "grow_square", "componentId": "animation.scale", "parameters": {"factor": 1.4}},
                          {"id": "first_hold", "componentId": "animation.wait"},
                          {"id": "last_hold", "componentId": "animation.wait"}],
                "edges": [{"id": f"show-{name}", "source": name, "target": f"show_{name}"} for name in ("circle", "dot", "square")]
                         + [{"id": "grow-square", "source": "square", "target": "grow_square"}],
            },
            "timeline": [{"nodeId": f"show_{name}", "start": 0, "duration": .5} for name in ("circle", "dot", "square")]
                        + [{"nodeId": "first_hold", "start": .5, "duration": .5},
                           {"nodeId": "grow_square", "start": 1, "duration": .5},
                           {"nodeId": "last_hold", "start": 1.5, "duration": .5}],
            "scene": {"frameWidth": 8, "pixelWidth": 320, "pixelHeight": 180, "frameRate": 12},
        }

        def compile_with_layout_fault(analysis):
            compiled = compile_analysis(analysis)
            self.assertTrue(compiled.valid, compiled.issues)
            before, wait, after = compiled.code.rpartition("        self.wait(0.5)\n")
            self.assertTrue(wait)
            fault = "        obj_circle.scale(1.5).shift(RIGHT)\n        self.remove(obj_dot)\n"
            return compiled.model_copy(update={"code": before + fault + wait + after})

        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}), TestClient(app) as client:
            with patch("app.routers.renders.compile_analysis", side_effect=compile_with_layout_fault):
                queued = client.post("/api/renders", json=body)
            self.assertEqual(queued.status_code, 202, queued.text)
            job_id = queued.json()["id"]
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                job = client.get(f"/api/renders/{job_id}").json()
                if job["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(.5)
            self.assertEqual(job["status"], "succeeded", client.get(f"/api/renders/{job_id}/logs").json())
            manifest = client.get(job["manifestUrl"]).json()
            report = manifest["visualReport"]
            self.assertTrue(manifest["verification"]["decoded"])
            findings = {(item["code"], item["nodeId"]): item for item in report["findings"]}
            for code, node in (("visual.layout_shift", "circle"), ("visual.unexpected_scale", "circle"), ("visual.object_missing", "dot")):
                finding = findings[(code, node)]
                self.assertEqual(finding["evidence"], "native_layout", report)
                self.assertLess(finding["referenceTime"], finding["time"])
                self.assertTrue(finding["referenceBoundsPx"])
            self.assertNotIn(("visual.unexpected_scale", "square"), findings)
            self.assertNotIn(("visual.object_missing", "square"), findings)
            self.assertNotIn(("visual.layout_shift", "square"), findings)
            self.assertGreater(report["samples"][-1]["foregroundFraction"], .001)
            checks = {item["name"]: item["status"] for item in report["checks"]}
            self.assertEqual(checks["layout_stability"], "findings")
            self.assertEqual(checks["expected_object_geometry"], "findings")

    def test_native_labels_report_clipping_overlap_size_and_contrast_at_decoded_times(self) -> None:
        labels = {
            "first": {"text": "First label", "x": 0, "y": 1, "font_size": 36},
            "second": {"text": "Second label", "x": 0, "y": 1, "font_size": 36},
            "cropped": {"text": "Cropped label", "x": 3.95, "y": -.8, "font_size": 36},
            "tiny": {"text": "tiny", "x": -2.8, "y": 0, "font_size": 12},
            "faint": {"text": "Low contrast", "x": 0, "y": -1.45, "font_size": 36, "color": "#252b34"},
        }
        body = {
            "sceneId": "label-scene", "revision": "original-labels",
            "graph": {
                "nodes": [{"id": name, "componentId": "typography.text", "parameters": values}
                          for name, values in labels.items()]
                         + [{"id": f"show_{name}", "componentId": "animation.fade_in"} for name in labels]
                         + [{"id": "hold", "componentId": "animation.wait"}],
                "edges": [{"id": f"wire_{name}", "source": name, "target": f"show_{name}"} for name in labels],
            },
            "timeline": [{"id": f"event_{name}", "nodeId": f"show_{name}", "start": 0, "duration": .5} for name in labels]
                        + [{"id": "event_hold", "nodeId": "hold", "start": .5, "duration": .5}],
            "scene": {"frameWidth": 8, "pixelWidth": 320, "pixelHeight": 180, "frameRate": 12},
        }
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}), TestClient(app) as client:
            queued = client.post("/api/renders", json=body)
            self.assertEqual(queued.status_code, 202, queued.text)
            job_id = queued.json()["id"]
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                job = client.get(f"/api/renders/{job_id}").json()
                if job["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(.5)
            log = client.get(f"/api/renders/{job_id}/logs").json()
            self.assertEqual(job["status"], "succeeded", log)
            manifest = client.get(job["manifestUrl"]).json()
            report = manifest["visualReport"]
            self.assertEqual(report["status"], "findings", (report, log))
            self.assertTrue(manifest["verification"]["decoded"])
            self.assertEqual(report["samples"][0]["nativeLabelCount"], 0)
            self.assertEqual(report["samples"][-1]["nativeLabelCount"], len(labels))
            observations = {(item["code"], item["nodeId"], item["relatedNodeId"]) for item in report["findings"]}
            self.assertIn(("visual.label_clipping", "cropped", None), observations)
            self.assertIn(("visual.label_overlap", "first", "second"), observations)
            self.assertIn(("visual.label_small", "tiny", None), observations)
            self.assertIn(("visual.label_low_contrast", "faint", None), observations)
            crop = next(item for item in report["findings"] if item["code"] == "visual.label_clipping")
            self.assertGreater(crop["boundsPx"][2], manifest["verification"]["width"])
            contrast = next(item for item in report["findings"] if item["code"] == "visual.label_low_contrast")
            self.assertLess(contrast["contrastRatio"], 2.5)
            sampled_times = {sample["time"] for sample in report["samples"] if sample["nativeLabelCount"] is not None}
            self.assertTrue(all(item["time"] in sampled_times for item in report["findings"] if item["code"].startswith("visual.label_")))
            job_dir = Path(data_dir) / "renders" / job_id
            source = (job_dir / "scene.py").read_text(encoding="utf-8")
            self.assertEqual(hashlib.sha256(source.encode()).hexdigest(), manifest["identity"]["sourceHash"])
            from app.visual.contract import NativeLabelTrace
            from app.visual.labels import align_trace
            trace = NativeLabelTrace.model_validate_json((job_dir / "native-labels.json").read_bytes())
            fading = [label for frame in trace.frames if frame.index < 6 for label in frame.labels]
            self.assertTrue(fading)
            self.assertTrue(all(not label.settled for label in fading))
            self.assertTrue(all(label.settled for label in trace.frames[-1].labels))
            self.assertEqual(align_trace(job_dir / "output.mp4", trace, 320, 180, "wrong-digest"), {})
            truncated = trace.model_copy(update={"frame_count": trace.frame_count - 1, "frames": trace.frames[:-1]})
            self.assertEqual(align_trace(job_dir / "output.mp4", truncated, 320, 180, trace.ir_digest), {})

            repair_url = f"/api/renders/{job_id}/visual-repair"
            repair_body = {key: body[key] for key in ("graph", "timeline", "scene", "sceneId")}
            repair_body.update(projectId="draft-labels", sourceRevision=body["revision"])
            patches = {
                "visual.label_clipping": ({"cropped"}, {"x"}),
                "visual.label_overlap": ({"first", "second"}, {"y"}),
                "visual.label_small": ({"tiny"}, {"font_size"}),
                "visual.label_low_contrast": ({"faint"}, {"color"}),
            }
            for code, (affected_ids, changed_keys) in patches.items():
                index = next(i for i, item in enumerate(report["findings"]) if item["code"] == code)
                proposed = client.post(repair_url, json={**repair_body, "findingIndex": index})
                self.assertEqual(proposed.status_code, 200, proposed.text)
                proposal = proposed.json()
                operation, = proposal["patch"]["operations"]
                self.assertEqual(operation["op"], "update_parameters")
                node_id = operation["node_id"]
                self.assertIn(node_id, affected_ids)
                self.assertEqual({key for key, value in operation["parameters"].items() if labels[node_id].get(key) != value}, changed_keys)
                self.assertEqual(proposal["visualRepair"]["finding"], report["findings"][index])
                self.assertEqual(proposal["visualRepair"]["jobId"], job_id)
                self.assertIn(f"render:{job_id}:visual:{index}", proposal["patch"]["evidence_ids"])
            self.assertEqual(client.post(repair_url, json={**repair_body, "findingIndex": 0, "sourceRevision": "stale"}).status_code, 409)
            modified = {**body["scene"], "background": "#444444"}
            self.assertEqual(client.post(repair_url, json={**repair_body, "findingIndex": 0, "scene": modified}).status_code, 409)

    def test_preview_at_timeline_end_returns_the_final_frame(self) -> None:
        example = Path(__file__).resolve().parents[3] / "examples" / "statistics_bin_observations.json"
        project = json.loads(example.read_text(encoding="utf-8"))
        request = {key: project[key] for key in ("graph", "timeline", "scene")}
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                def preview(at: float):
                    response = client.post("/api/graphs/preview-frame", json={**request, "time": at})
                    self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
                    self.assertTrue(response.content.startswith(b"\x89PNG\r\n\x1a\n"))
                    return response

                last = preview(2)
                self.assertEqual(last.headers["X-Preview-Time"], "2.000000")
                self.assertEqual(last.content, preview(1.75).content)
                self.assertNotEqual(last.content, preview(0).content)

    def test_three_documented_demo_projects_render_verified_mp4s(self) -> None:
        examples_dir = Path(__file__).resolve().parents[3] / "examples"
        demo_names = ("geometry_circle.json", "algebra_parabola.json", "physics_projectile.json")
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                for demo_name in demo_names:
                    with self.subTest(demo=demo_name):
                        project = json.loads((examples_dir / demo_name).read_text(encoding="utf-8"))
                        scene = {**project["scene"], "frameRate": 12}
                        response = client.post("/api/renders", json={
                            "graph": project["graph"],
                            "timeline": project["timeline"],
                            "scene": scene,
                        })
                        self.assertEqual(response.status_code, 202, response.text)
                        job_id = response.json()["id"]
                        deadline = time.monotonic() + 120
                        job = response.json()
                        while time.monotonic() < deadline:
                            job = client.get(f"/api/renders/{job_id}").json()
                            if job["status"] in {"succeeded", "failed", "cancelled"}:
                                break
                            time.sleep(0.5)
                        diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                        self.assertEqual(job["status"], "succeeded", diagnostic)
                        artifact = client.get(f"/api/renders/{job_id}/artifacts")
                        self.assertEqual(artifact.status_code, 200)
                        self.assertEqual(artifact.headers["content-type"], "video/mp4")
                        self.assertEqual(artifact.content[4:8], b"ftyp")
                        self.assertGreater(len(artifact.content), 1000)
                        self.assertTrue((Path(data_dir) / "renders" / job_id / "scene.py").is_file())

    def test_priority_workflow_examples_render_verified_mp4s(self) -> None:
        examples_dir = Path(__file__).resolve().parents[3] / "examples"
        fixtures = {
            "algebra_match_equation_terms.json": ("TransformMatchingTex", 0.2, 2.3),
            "calculus_a_moving_secant.json": ("always_redraw(lambda: Line(", 2.1, 5.0),
            "linear_algebra_shear_a_grid_and_its_basis.json": ("ApplyMatrix([[1.0, 1.0], [0.0, 1.0]]", 0.4, 2.8),
        }
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                for example_name, (expected_source, early_time, late_time) in fixtures.items():
                    with self.subTest(example=example_name):
                        project = json.loads((examples_dir / example_name).read_text(encoding="utf-8"))
                        response = client.post("/api/renders", json={
                            "graph": project["graph"],
                            "timeline": project["timeline"],
                            "scene": {**project["scene"], "frameRate": 12, "pixelWidth": 320, "pixelHeight": 180},
                        })
                        self.assertEqual(response.status_code, 202, response.text)
                        job_id = response.json()["id"]
                        deadline = time.monotonic() + 120
                        job = response.json()
                        while time.monotonic() < deadline:
                            job = client.get(f"/api/renders/{job_id}").json()
                            if job["status"] in {"succeeded", "failed", "cancelled"}:
                                break
                            time.sleep(0.5)
                        diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                        self.assertEqual(job["status"], "succeeded", diagnostic)
                        artifact = client.get(f"/api/renders/{job_id}/artifacts")
                        self.assertEqual(artifact.status_code, 200)
                        self.assertEqual(artifact.headers["content-type"], "video/mp4")
                        self.assertEqual(artifact.content[4:8], b"ftyp")
                        self.assertGreater(len(artifact.content), 1000)
                        output_path = Path(data_dir) / "renders" / job_id / "output.mp4"
                        generated_source = (Path(data_dir) / "renders" / job_id / "scene.py").read_text(encoding="utf-8")
                        self.assertIn(expected_source, generated_source)
                        subprocess.run(["ffmpeg", "-v", "error", "-i", str(output_path), "-f", "null", "-"],
                                       check=True, capture_output=True, text=True)
                        metadata = subprocess.run([
                            "ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height,nb_frames", "-of", "json", str(output_path),
                        ], check=True, capture_output=True, text=True)
                        stream = json.loads(metadata.stdout)["streams"][0]
                        self.assertEqual((stream["width"], stream["height"]), (320, 180))
                        self.assertGreater(int(stream["nb_frames"]), 1)
                        frame_hashes = []
                        for timestamp in (early_time, late_time):
                            frame = subprocess.run([
                                "ffmpeg", "-v", "error", "-ss", str(timestamp), "-i", str(output_path),
                                "-frames:v", "1", "-vf", "scale=32:18", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
                            ], check=True, capture_output=True)
                            self.assertEqual(len(frame.stdout), 32 * 18 * 3)
                            frame_hashes.append(frame.stdout)
                        self.assertNotEqual(frame_hashes[0], frame_hashes[1],
                                            "The lesson must visibly change between the sampled frames.")

    def test_new_catalog_examples_render_with_semantic_color_evidence(self) -> None:
        examples_dir = Path(__file__).resolve().parents[3] / "examples"
        fixtures = {
            "calculus_riemann_rectangles.json": ("get_riemann_rectangles", 0.25, 1.45, "blue"),
            "typography_highlight_a_product_term.json": ("SurroundingRectangle", 0.55, 1.75, "warm"),
            "three_d_orbit_a_vector.json": ("self.move_camera", 1.1, 2.25, "pink"),
        }
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                for example_name, (expected_source, early_time, late_time, color_kind) in fixtures.items():
                    with self.subTest(example=example_name):
                        project = json.loads((examples_dir / example_name).read_text(encoding="utf-8"))
                        response = client.post("/api/renders", json={
                            "graph": project["graph"], "timeline": project["timeline"],
                            "scene": {**project["scene"], "frameRate": 12, "pixelWidth": 320, "pixelHeight": 180},
                        })
                        self.assertEqual(response.status_code, 202, response.text)
                        job_id = response.json()["id"]
                        deadline = time.monotonic() + 120
                        job = response.json()
                        while time.monotonic() < deadline:
                            job = client.get(f"/api/renders/{job_id}").json()
                            if job["status"] in {"succeeded", "failed", "cancelled"}:
                                break
                            time.sleep(0.5)
                        diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                        self.assertEqual(job["status"], "succeeded", diagnostic)
                        output_path = Path(data_dir) / "renders" / job_id / "output.mp4"
                        generated_source = (Path(data_dir) / "renders" / job_id / "scene.py").read_text(encoding="utf-8")
                        self.assertIn(expected_source, generated_source)
                        subprocess.run(["ffmpeg", "-v", "error", "-i", str(output_path), "-f", "null", "-"],
                                       check=True, capture_output=True, text=True)
                        metadata = subprocess.run([
                            "ffprobe", "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height,nb_frames", "-of", "json", str(output_path),
                        ], check=True, capture_output=True, text=True)
                        stream = json.loads(metadata.stdout)["streams"][0]
                        self.assertEqual((stream["width"], stream["height"]), (320, 180))
                        self.assertGreater(int(stream["nb_frames"]), 1)
                        frames = []
                        for timestamp in (early_time, late_time):
                            frame = subprocess.run([
                                "ffmpeg", "-v", "error", "-ss", str(timestamp), "-i", str(output_path),
                                "-frames:v", "1", "-vf", "scale=320:180", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1",
                            ], check=True, capture_output=True).stdout
                            self.assertEqual(len(frame), 320 * 180 * 3)
                            frames.append(frame)
                        self.assertNotEqual(frames[0], frames[1])
                        rgb = [tuple(frames[1][index:index + 3]) for index in range(0, len(frames[1]), 3)]
                        if color_kind == "blue":
                            semantic_pixels = sum(1 for red, green, blue in rgb if blue > red + 35 and blue > green + 10 and blue > 110)
                        elif color_kind == "pink":
                            semantic_pixels = sum(1 for red, green, blue in rgb if red > green + 36 and blue > green + 16 and red > 132)
                        else:
                            semantic_pixels = sum(1 for red, green, blue in rgb if red > blue + 35 and green > blue + 20 and red > 110)
                        self.assertGreater(semantic_pixels, 20, f"Expected the {color_kind} plotted region to be visible.")
                        if color_kind == "warm":
                            report = client.get(job["manifestUrl"]).json()["visualReport"]
                            self.assertGreater(report["samples"][-1]["nativeLabelCount"], 0, (report, diagnostic))
                            self.assertIn("scene_end", report["samples"][-1]["reasons"])

    def test_render_endpoint_returns_a_verified_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                response = client.post("/api/renders", json={
                    "graph": {
                        "nodes": [
                            {"id": "circle", "componentId": "geometry.circle", "parameters": {"radius": 1}},
                            {"id": "draw", "componentId": "animation.create"},
                            {"id": "move", "componentId": "animation.shift", "parameters": {"x": 1.5, "y": 0.5}},
                        ],
                        "edges": [
                            {"id": "circle-draw", "source": "circle", "target": "draw"},
                            {"id": "circle-move", "source": "circle", "target": "move"},
                        ],
                    },
                    "timeline": [
                        {"nodeId": "draw", "start": 0, "duration": 0.5, "easing": "linear"},
                        {"nodeId": "move", "start": 0.5, "duration": 0.5, "easing": "ease_in_sine"},
                    ],
                    "scene": {"quality": "preview"},
                })
                self.assertEqual(response.status_code, 202, response.text)
                job_id = response.json()["id"]
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.5)
                diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                self.assertEqual(job["status"], "succeeded", diagnostic)
                artifact = client.get(f"/api/renders/{job_id}/artifacts")
                self.assertEqual(artifact.status_code, 200)
                self.assertEqual(artifact.headers["content-type"], "video/mp4")
                self.assertGreater(len(artifact.content), 1000)
                self.assertEqual(artifact.content[4:8], b"ftyp")
                scene_source = Path(data_dir) / "renders" / job_id / "scene.py"
                self.assertIn("set_rate_func(rate_functions.ease_in_sine)", scene_source.read_text(encoding="utf-8"))

    def test_analytic_physics_paths_render_as_a_real_video(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                response = client.post("/api/renders", json={
                    "graph": {"nodes": [
                        {"id": "scene", "componentId": "scene.create"},
                        {"id": "resolution", "componentId": "scene.configure_resolution", "parameters": {"pixel_width": 320, "pixel_height": 180}},
                        {"id": "fps", "componentId": "scene.set_frame_rate", "parameters": {"frame_rate": 12}},
                        {"id": "kinematic", "componentId": "physics.kinematic_path", "parameters": {"duration": 1}},
                        {"id": "oscillation", "componentId": "physics.oscillation_path", "parameters": {"duration": 1, "frequency": 1}},
                        {"id": "dot_a", "componentId": "geometry.dot"},
                        {"id": "dot_b", "componentId": "geometry.dot", "parameters": {"x": 0, "y": 1, "color": "#f0a060"}},
                        {"id": "move_a", "componentId": "animation.move_along_path"},
                        {"id": "move_b", "componentId": "animation.move_along_path"},
                    ], "edges": [
                        {"id": "scene-resolution", "source": "scene", "target": "resolution", "sourceHandle": "scene", "targetHandle": "scene"},
                        {"id": "resolution-fps", "source": "resolution", "target": "fps", "sourceHandle": "scene", "targetHandle": "scene"},
                        {"id": "a-dot", "source": "dot_a", "target": "move_a"},
                        {"id": "a-path", "source": "kinematic", "target": "move_a", "targetHandle": "path"},
                        {"id": "b-dot", "source": "dot_b", "target": "move_b"},
                        {"id": "b-path", "source": "oscillation", "target": "move_b", "targetHandle": "path"},
                    ]},
                    "timeline": [
                        {"nodeId": "move_a", "start": 0, "duration": 1, "easing": "linear"},
                        {"nodeId": "move_b", "start": 0, "duration": 1, "easing": "linear"},
                    ],
                    "scene": {"quality": "preview"},
                })
                self.assertEqual(response.status_code, 202, response.text)
                job_id = response.json()["id"]
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.5)
                diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                self.assertEqual(job["status"], "succeeded", diagnostic)
                artifact = client.get(f"/api/renders/{job_id}/artifacts")
                self.assertEqual(artifact.status_code, 200)
                self.assertEqual(artifact.headers["content-type"], "video/mp4")
                self.assertGreater(len(artifact.content), 1000)
                self.assertEqual(artifact.content[4:8], b"ftyp")
                output_path = Path(data_dir) / "renders" / job_id / "output.mp4"
                metadata = subprocess.run([
                    "ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height,r_frame_rate", "-of", "json", str(output_path),
                ], check=True, capture_output=True, text=True)
                stream = json.loads(metadata.stdout)["streams"][0]
                self.assertEqual((stream["width"], stream["height"]), (320, 180))
                self.assertEqual(stream["r_frame_rate"], "12/1")

    def test_typed_force_and_spring_physics_render_through_the_api(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                response = client.post("/api/renders", json={
                    "graph": {"nodes": [
                        {"id": "position", "componentId": "physics.position", "parameters": {"x": -2, "y": 0}},
                        {"id": "velocity", "componentId": "physics.velocity", "parameters": {"x": 1, "y": 0}},
                        {"id": "force", "componentId": "physics.force", "parameters": {"x": 0, "y": -12}},
                        {"id": "mass", "componentId": "physics.mass", "parameters": {"mass": 2}},
                        {"id": "acceleration", "componentId": "physics.force_to_acceleration"},
                        {"id": "kinematic", "componentId": "physics.kinematic_path", "parameters": {"duration": 1}},
                        {"id": "spring", "componentId": "physics.spring_path", "parameters": {
                            "spring_constant": 6, "displacement": 1, "initial_velocity": 0.2,
                            "center_x": 3, "duration": 1,
                        }},
                        {"id": "body_a", "componentId": "geometry.dot", "parameters": {"x": -2}},
                        {"id": "body_b", "componentId": "geometry.dot", "parameters": {"x": 4, "color": "#f0a060"}},
                        {"id": "move_a", "componentId": "animation.move_along_path"},
                        {"id": "move_b", "componentId": "animation.move_along_path"},
                    ], "edges": [
                        {"id": "position-kinematic", "source": "position", "target": "kinematic", "sourceHandle": "position", "targetHandle": "position"},
                        {"id": "velocity-kinematic", "source": "velocity", "target": "kinematic", "sourceHandle": "velocity", "targetHandle": "velocity"},
                        {"id": "force-acceleration", "source": "force", "target": "acceleration", "sourceHandle": "force", "targetHandle": "force"},
                        {"id": "mass-acceleration", "source": "mass", "target": "acceleration", "sourceHandle": "mass", "targetHandle": "mass"},
                        {"id": "acceleration-kinematic", "source": "acceleration", "target": "kinematic", "sourceHandle": "acceleration", "targetHandle": "acceleration"},
                        {"id": "mass-spring", "source": "mass", "target": "spring", "sourceHandle": "mass", "targetHandle": "mass"},
                        {"id": "body-a-move", "source": "body_a", "target": "move_a"},
                        {"id": "kinematic-move", "source": "kinematic", "target": "move_a", "targetHandle": "path"},
                        {"id": "body-b-move", "source": "body_b", "target": "move_b"},
                        {"id": "spring-move", "source": "spring", "target": "move_b", "targetHandle": "path"},
                    ]},
                    "timeline": [
                        {"nodeId": "move_a", "start": 0, "duration": 1, "easing": "linear"},
                        {"nodeId": "move_b", "start": 0, "duration": 1, "easing": "linear"},
                    ],
                    "scene": {"quality": "preview", "pixelWidth": 320, "pixelHeight": 180, "frameRate": 12},
                })
                self.assertEqual(response.status_code, 202, response.text)
                job_id = response.json()["id"]
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.5)
                diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                self.assertEqual(job["status"], "succeeded", diagnostic)
                artifact = client.get(f"/api/renders/{job_id}/artifacts")
                self.assertEqual(artifact.status_code, 200)
                self.assertEqual(artifact.headers["content-type"], "video/mp4")
                self.assertEqual(artifact.content[4:8], b"ftyp")
                source = (Path(data_dir) / "renders" / job_id / "scene.py").read_text(encoding="utf-8")
                self.assertIn("obj_acceleration = obj_force / obj_mass", source)
                self.assertIn("np.sqrt(6.0 / obj_mass)", source)
                metadata = subprocess.run([
                    "ffprobe", "-v", "error", "-select_streams", "v:0",
                    "-show_entries", "stream=width,height,r_frame_rate", "-of", "json",
                    str(Path(data_dir) / "renders" / job_id / "output.mp4"),
                ], check=True, capture_output=True, text=True)
                stream = json.loads(metadata.stdout)["streams"][0]
                self.assertEqual((stream["width"], stream["height"]), (320, 180))
                self.assertEqual(stream["r_frame_rate"], "12/1")

    def test_repeat_control_renders_repeated_emphasis_to_a_verified_video(self) -> None:
        with tempfile.TemporaryDirectory() as data_dir, patch.dict(os.environ, {"MANIM_STUDIO_DATA_DIR": data_dir}):
            with TestClient(app) as client:
                response = client.post("/api/renders", json={
                    "graph": {"nodes": [
                        {"id": "circle", "componentId": "geometry.circle"},
                        {"id": "draw", "componentId": "animation.create"},
                        {"id": "pulse", "componentId": "animation.indicate"},
                        {"id": "repeat", "componentId": "control.repeat", "parameters": {"count": 3}},
                    ], "edges": [
                        {"id": "circle-draw", "source": "circle", "target": "draw"},
                        {"id": "circle-pulse", "source": "circle", "target": "pulse"},
                        {"id": "pulse-repeat", "source": "pulse", "target": "repeat",
                         "sourceHandle": "animation", "targetHandle": "animation"},
                    ]},
                    "timeline": [
                        {"nodeId": "draw", "start": 0, "duration": 0.25},
                        {"nodeId": "pulse", "start": 0.25, "duration": 0.75},
                    ],
                    "scene": {"quality": "preview"},
                })
                self.assertEqual(response.status_code, 202, response.text)
                job_id = response.json()["id"]
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    job = client.get(f"/api/renders/{job_id}").json()
                    if job["status"] in {"succeeded", "failed", "cancelled"}:
                        break
                    time.sleep(0.5)
                diagnostic = {**job, "logs": client.get(f"/api/renders/{job_id}/logs").json()}
                self.assertEqual(job["status"], "succeeded", diagnostic)
                artifact = client.get(f"/api/renders/{job_id}/artifacts")
                self.assertEqual(artifact.status_code, 200)
                self.assertEqual(artifact.content[4:8], b"ftyp")
                scene_source = Path(data_dir) / "renders" / job_id / "scene.py"
                self.assertEqual(scene_source.read_text(encoding="utf-8").count("Indicate(obj_circle"), 3)


if __name__ == "__main__":
    unittest.main()
