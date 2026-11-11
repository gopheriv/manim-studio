from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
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
