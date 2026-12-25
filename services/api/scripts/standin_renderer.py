"""A STAND-IN for the private renderer, to test the editor's remote rendering without a second machine.

It runs the real renderer API (MANIM_STUDIO_ROLE=renderer: bearer token, route allowlist, job queue, cancellation,
FFmpeg verification, visual checks and the signed-off manifest), but its engine writes an FFmpeg test pattern instead
of starting ManimCE. Its videos are test patterns of the right size, frame rate and length, not your scenes. Use it only
to check the editor's round trip; it is not a renderer.

    services/api/.venv/Scripts/python scripts/standin_renderer.py --data DIR --token-file FILE [--port 8790]
        [--seconds 6]

--seconds slows each render down so cancellation and editor restarts can be tested while one runs.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

API_ROOT = Path(__file__).resolve().parents[1]
STANDIN_NOTE = "STAND-IN renderer: FFmpeg test pattern, not ManimCE"


def engine(source: Path, media_dir: Path, quality: str, seconds: float) -> int:
    """Write a test pattern where ManimCE would have written the scene's MP4."""
    sys.path.insert(0, str(API_ROOT))
    from app.schemas import preset_pixel_dimensions

    code = source.read_text(encoding="utf-8")
    fps = int(re.search(r"^config\.frame_rate = (\d+)$", code, re.MULTILINE).group(1))
    width = re.search(r"^config\.pixel_width = (\d+)$", code, re.MULTILINE)
    height = re.search(r"^config\.pixel_height = (\d+)$", code, re.MULTILINE)
    size = (int(width.group(1)), int(height.group(1))) if width and height else preset_pixel_dimensions(quality)
    duration = 1.0
    ir = source.with_name("scene.ir.json")
    if ir.is_file():
        events = json.loads(ir.read_text(encoding="utf-8")).get("events", [])
        duration = max([float(event.get("end") or event["start"] + event["duration"]) for event in events] or [1.0])
    print(f"{STANDIN_NOTE}. Writing {size[0]}x{size[1]} at {fps} fps for {duration:.2f}s.", flush=True)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:  # Long enough to cancel or restart the editor mid-render.
        time.sleep(0.2)
    output = media_dir / "videos" / "scene" / f"{size[1]}p{fps}" / "GeneratedScene.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("FFmpeg is required by the stand-in renderer.", flush=True)
        return 1
    return subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                           f"testsrc2=size={size[0]}x{size[1]}:rate={fps}:duration={duration:.3f}",
                           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(output)]).returncode


def serve(arguments: argparse.Namespace) -> None:
    token = Path(arguments.token_file).read_text(encoding="utf-8").strip()
    for name in ("DATABASE_URL", "OPENAI_API_KEY", "MANIM_STUDIO_QDRANT_URL", "MANIM_STUDIO_RENDERER_URL"):
        os.environ.pop(name, None)
    os.environ.update({
        "MANIM_STUDIO_ROLE": "renderer", "MANIM_STUDIO_ACCESS_MODE": "local", "MANIM_STUDIO_API_TOKEN": token,
        "MANIM_STUDIO_DATA_DIR": str(Path(arguments.data).resolve()), "MANIM_STUDIO_AUTO_CREATE_SCHEMA": "true",
        "MANIM_STUDIO_RENDER_QUEUE": "local", "MANIM_STUDIO_SELF_SIGNUP": "false",
        "MANIM_STUDIO_LLM_PROVIDER": "disabled", "MANIM_STUDIO_VISION_PROVIDER": "disabled",
        "MANIM_STUDIO_EMBEDDING_PROVIDER": "none",
        "MANIM_STUDIO_RELEASE": STANDIN_NOTE,
    })
    sys.path.insert(0, str(API_ROOT))
    import uvicorn

    from app import engine as engines

    class StandInEngine(engines.ManimCEEngine):
        def render_command(self, source: Path, media_dir: Path, quality: str, *, renderer: str = "cairo") -> list[str]:
            if quality not in {"preview", "production"}:
                raise ValueError(f"Unsupported render quality '{quality}'.")
            # An argument, not an environment variable: renders run with a reduced environment.
            return [sys.executable, str(Path(__file__).resolve()), "engine", str(source), str(media_dir), quality,
                    str(arguments.seconds)]

    engines._ENGINES["manim_ce"] = StandInEngine()
    from app.retrieval import docs_loader, knowledge

    # The renderer answers no searches, and the stand-in must not load the Manim library either.
    docs_loader.load_installed_api_records = knowledge.load_installed_api_records = lambda *args, **kwargs: []
    from app.main import app

    print(f"{STANDIN_NOTE}. Listening on http://127.0.0.1:{arguments.port}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=arguments.port, access_log=False)


def main() -> None:
    if len(sys.argv) == 6 and sys.argv[1] == "engine":
        raise SystemExit(engine(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], float(sys.argv[5])))
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", required=True, help="An empty directory for the stand-in's jobs and database.")
    parser.add_argument("--token-file", required=True, help="The same token file the editor reads.")
    parser.add_argument("--port", type=int, default=8790)
    parser.add_argument("--seconds", type=float, default=0, help="Extra time each render takes.")
    serve(parser.parse_args())


if __name__ == "__main__":
    main()
