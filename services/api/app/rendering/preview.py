"""Cached low-quality native preview rendering and verified still-frame extraction."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..account_context import account_id
from ..account_quotas import preview_slot
from ..config import get_settings
from ..engine import get_engine
from ..native_failure import FAILURE_FILE, NOTES_FILE
from ..native_progress import OPTIONS_FILE
from ..render_cache import cache_lock, cached_artifact_with_verification, prune_cache
from ..render_identity import ArtifactManifest, verify_profile
from ..schemas import SourceMapEntry
from ..storage import data_root
from ..telemetry import record as record_telemetry
from ..telemetry import stage
from ..warm_native import WarmJob
from .diagnostics import SANDBOX_BUSY, _source_map_adapter, failure_issues, sandbox_required
from .models import PreviewRenderFailed
from .preview_frames import VerifiedPreviewFrames
from .preview_sections import PreviewSectionPlan, PreviewSections, section_config_clear, section_enabled
from .reuse import kept_animations, write_options
from .warm_pool import warm_enabled, warm_job_key

if TYPE_CHECKING:
    from .manager import RenderManager


class PreviewRenderer:
    def __init__(self, manager: RenderManager) -> None:
        self.manager = manager
        self.frames = VerifiedPreviewFrames()
        # Set while preview_lock is held: the animations of earlier stills, and who typesets formulas.
        self.partial: Path | None = None
        self.formulas = "latex"
        self.sections = PreviewSections()

    def preview_frame(
        self,
        code: str,
        time_seconds: float,
        *,
        ir_digest: str | None = None,
        compiler: str | None = None,
        profile: dict[str, Any] | None = None,
        source_map: list[SourceMapEntry] | None = None,
        renderer: str = "cairo",
        formulas: str = "latex",
        compiled_source_hash: str | None = None,
        section_scope: tuple[str, str] | None = None,
    ) -> tuple[bytes, int]:
        """Render one cached low-quality scene and extract a still frame at the requested time."""
        from .. import rendering as rendering_pkg

        if renderer not in {"cairo", "opengl"}:
            raise ValueError(f"Unsupported preview renderer '{renderer}'.")
        if renderer == "opengl" and sandbox_required():
            raise ValueError(
                "OpenGL GPU previews are unavailable inside the CPU container sandbox. "
                "Switch to Cairo or a GPU remote renderer."
            )
        started = time.monotonic()
        preview_root = data_root() / "previews"
        if owner := account_id.get():
            preview_root /= owner
        preview_root.mkdir(parents=True, exist_ok=True)
        if formulas != "latex" and sandbox_required():
            raise ValueError("Built-in formulas are not available in the container sandbox, which has LaTeX.")
        typesetting = {"formulas": formulas} if formulas != "latex" else {}
        with stage("preview_dependencies"):
            # The backend is part of the dependency inventory, so Cairo and OpenGL previews never share a cache entry.
            identity = rendering_pkg.render_identity(
                code, ir_digest=ir_digest, compiler=compiler, profile=profile, renderer=renderer, **typesetting
            )
        key = identity.cache_key()
        entry = preview_root / key
        with preview_slot(self.manager.timeout_seconds), self.manager.preview_lock:
            with cache_lock(preview_root, key, self.manager.timeout_seconds) as acquired:
                if not acquired:
                    raise TimeoutError("The native preview cache is busy. Try the frame again.")
                with stage("preview_cache_lookup"):
                    cached = cached_artifact_with_verification(entry, identity)
                record_telemetry("preview_cache", hit=cached is not None)
                reusable = cached is not None
                if cached is not None:
                    video, verification = cached
                else:
                    entry.mkdir(parents=True, exist_ok=True)
                    video = entry / f"output-{rendering_pkg.uuid4().hex}.mp4"
                    started_at = datetime.now(UTC)
                    backend_options = {"renderer": renderer} if renderer != "cairo" else {}
                    warm_key = warm_job_key(self.manager.queue_mode, identity, compiled_source_hash, entry / "native")
                    if warm_key is not None and compiled_source_hash is not None:
                        backend_options.update(warm_key=warm_key, compiled_source_hash=compiled_source_hash)
                    settings = get_settings()
                    plan = None
                    if (section_scope and section_enabled() and compiled_source_hash == identity.source_hash
                            and self.manager.queue_mode == "local" and renderer == "cairo" and not sandbox_required()
                            and settings.hosted.role == "studio" and not settings.hosted.hosted_mode and section_config_clear(entry / "native")):
                        plan = self.sections.plan(code, identity, owner, section_scope)
                    section_options = {"section_plan": plan} if plan is not None else {}
                    # An opted-in section plan brings its own clips; it never mixes with the animations kept on disk.
                    earlier = nullcontext(None) if renderer != "cairo" or sandbox_required() or plan is not None else kept_animations(
                        identity, account_id.get(), ("still frames", None))
                    self.formulas = formulas
                    with stage("preview_native_render"), earlier as self.partial:
                        self.manager._render_preview_video(
                            code,
                            video,
                            entry,
                            source_map=source_map,
                            reuse_native=identity.environment.cacheable,
                            **section_options, **backend_options,
                        )
                    try:
                        verification = rendering_pkg.verify_video(video, self.manager.timeout_seconds)
                        verify_profile(verification, identity.render_profile)
                        environment_after = rendering_pkg.capture_environment(code, renderer=renderer, **typesetting)
                        manifest = ArtifactManifest(
                            identity=identity,
                            startedAt=started_at,
                            completedAt=datetime.now(UTC),
                            artifact=video.name,
                            verification=verification,
                            environmentStable=environment_after == identity.environment,
                            diagnostics=identity.environment.findings + environment_after.findings,
                        )
                        reusable = identity.environment.cacheable and manifest.environment_stable
                        if plan is not None:
                            if plan.reuse and (not reusable or not section_config_clear(entry / "native")):
                                record_telemetry("preview_sections", eligible=True, hits=0, sections=len(plan.keys), reason="environment_changed")
                                raise RuntimeError("Render dependencies changed while reusing a preview section. Retry the preview.")
                        rendering_pkg.atomic_json(entry / "manifest.json", manifest.model_dump_json(by_alias=True, indent=2).encode())
                    except BaseException:
                        # A failed verification cannot replace a previous complete/verified generation.
                        video.unlink(missing_ok=True)
                        raise
                    if plan is not None:
                        if reusable and verification.decoded:
                            self.sections.publish(plan)
                        record_telemetry("preview_sections", eligible=True, hits=plan.hits, sections=len(plan.keys),
                                         published=len(plan.fresh) if reusable and verification.decoded else 0)
                    for previous in entry.glob("output-*.mp4"):
                        if previous != video:
                            previous.unlink(missing_ok=True)
                os.utime(entry, None)
                frame_rate = identity.render_profile.get("frameRate", 30)
                with stage("preview_frame_extraction"):
                    seconds = max(0.0, time_seconds)
                    if reusable:
                        image = self.frames.extract(
                            entry, video, verification, seconds, isolated=sandbox_required(), frame_rate=frame_rate,
                            timeout=self.manager.timeout_seconds, fallback=self.manager._extract_preview_frame,
                        )
                    else:
                        image = self.manager._extract_preview_frame(video, seconds, frame_rate=frame_rate)
            prune_cache(preview_root, entry)
        return image, round((time.monotonic() - started) * 1000)

    def render_preview_video(
        self,
        code: str,
        cached_video: Path,
        preview_root: Path,
        *,
        source_map: list[SourceMapEntry] | None = None,
        reuse_native: bool = True,
        renderer: str = "cairo",
        warm_key: str | None = None,
        compiled_source_hash: str | None = None,
        section_plan: PreviewSectionPlan | None = None,
    ) -> None:
        from .. import rendering as rendering_pkg

        if self.manager.queue_mode == "remote":
            raise RuntimeError("Still frames render on the private renderer in remote mode.")
        isolated = sandbox_required()
        if renderer == "opengl" and isolated:
            raise ValueError("OpenGL GPU previews are unavailable inside the CPU container sandbox.")
        if section_plan is not None and (isolated or renderer != "cairo" or self.manager.queue_mode != "local"
                                         or get_settings().hosted.role != "studio"):
            raise ValueError("Section reuse requires a trusted local Cairo preview.")
        if section_plan is not None:
            reuse_native = False  # No existing mutable Manim workspace or play hashes on a cross-revision render.
        native_name = "native" if renderer == "cairo" else f"native-{renderer}"
        # Do not nest section attempts under two long content-addressed paths: stock Windows
        # Manim/PyAV can hit MAX_PATH before even opening its private partial_movie_files directory.
        attempt = tempfile.TemporaryDirectory(prefix="msp5-") if section_plan is not None else None
        job_dir = Path(attempt.name) if attempt else preview_root / (
            native_name if reuse_native and not isolated else f"native-{rendering_pkg.uuid4().hex[:12]}"
        )
        try:
            if not attempt:
                job_dir.mkdir(parents=True, exist_ok=True)
            if source_map:
                (job_dir / "source-map.json").write_bytes(_source_map_adapter.dump_json(source_map, by_alias=True))
            source = job_dir / "scene.py"
            source.write_text(code, encoding="utf-8")
            media_dir = job_dir / "media"
            command = get_engine().render_command(source, media_dir, "preview", renderer=renderer)
            if section_plan is not None:
                section_plan.stage(media_dir)  # Makes its own private folder.
            else:
                media_dir.mkdir(exist_ok=not isolated)
            for earlier in (FAILURE_FILE, NOTES_FILE, OPTIONS_FILE):
                (media_dir / earlier).unlink(missing_ok=True)
            write_options(media_dir, self.partial, self.formulas)
            if section_plan is not None:
                if command[1:3] != ["-m", "manim"]:
                    raise ValueError("Section reuse requires the pinned Manim compiler renderer.")
                launcher = Path(__file__).resolve().parents[1] / "native_label_capture.py"
                command = [command[0], str(launcher), str(media_dir / "preview-sections-encoding.started"), "",
                           *command[3:-2], "--disable_caching", *command[-2:]]
            if isolated:
                command = self.manager._sandbox_command(source, media_dir, "preview")
            else:
                command = self.manager._frame_capture_command(command, job_dir, media_dir, None, {})
            log_path = job_dir / "render.log"
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            started = time.monotonic()
            with log_path.open("w", encoding="utf-8", errors="replace") as log:
                log.write("Starting bounded ManimCE still-frame preview.\n")
                log.flush()
                env = self.manager._renderer_environment()
                eligible = (warm_key and compiled_source_hash and not isolated and not os.path.lexists(job_dir / "manim.cfg")
                            and warm_enabled(self.manager.queue_mode))
                job = WarmJob.for_command(job_dir, media_dir, command, compiled_source_hash, "preview") if eligible else None
                process = self.manager._warm_pool.take(warm_key, job, kind="preview")
                supervised = process is not None
                if process is None:
                    process = rendering_pkg.subprocess.Popen(
                        command,
                        cwd=job_dir,
                        env={**env, "MANIM_STUDIO_VERIFIED_PREVIEW_SOURCE": section_plan.source_hash} if section_plan else env,
                        stdout=log,
                        stderr=subprocess.STDOUT,
                        text=True,
                        creationflags=creationflags,
                        start_new_session=os.name != "nt",
                    )
                try:
                    while process.poll() is None:
                        if time.monotonic() - started > self.manager.timeout_seconds:
                            if not supervised:
                                self.manager._terminate_process(process)
                            raise TimeoutError(f"Preview render exceeded the {self.manager.timeout_seconds}-second limit.")
                        try:
                            process.wait(timeout=0.25)
                        except subprocess.TimeoutExpired:
                            pass
                finally:
                    if supervised:
                        self.manager._stop_supervised_render(process)
                if process.returncode == SANDBOX_BUSY:
                    raise PreviewRenderFailed("The render service is busy. Try the preview again in a minute.", [])
                if process.returncode != 0:
                    detail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
                    raise PreviewRenderFailed(
                        f"ManimCE exited with code {process.returncode}. {detail}",
                        failure_issues(job_dir, media_dir, log_path, process.returncode),
                    )
                if job is not None:
                    self.manager._warm_pool.prime(warm_key, env)
            candidates = sorted(media_dir.rglob("*.mp4"), key=lambda path: path.stat().st_mtime, reverse=True)
            candidates = [
                path for path in candidates
                if path.is_file() and path.stat().st_size > 1024 and "partial_movie_files" not in path.parts
            ]
            if not candidates:
                raise RuntimeError("ManimCE finished without producing a preview MP4.")
            with candidates[0].open("rb") as artifact:
                if artifact.read(8)[4:8] != b"ftyp":
                    raise RuntimeError("ManimCE preview did not contain a valid MP4 file signature.")
            temporary_video = cached_video.with_suffix(".tmp.mp4")
            shutil.copy2(candidates[0], temporary_video)
            temporary_video.replace(cached_video)
            if section_plan is not None:
                section_plan.collect(media_dir)
        except BaseException:
            cached_video.unlink(missing_ok=True)
            raise
        finally:
            if attempt:
                attempt.cleanup()
            elif (not reuse_native or isolated) and job_dir.parent.resolve() == preview_root.resolve() and not job_dir.is_symlink():
                shutil.rmtree(job_dir, ignore_errors=True)

    def extract_preview_frame(self, video: Path, time_seconds: float, *, frame_rate: int = 30) -> bytes:
        from .. import rendering as rendering_pkg

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise FileNotFoundError("FFmpeg is required to extract a preview frame.")
        prefix = [ffmpeg, "-hide_banner", "-loglevel", "error"]
        output = ["-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "pipe:1"]
        environment = self.manager._renderer_environment()

        def extract(arguments: list[str]) -> subprocess.CompletedProcess[bytes]:
            return rendering_pkg.subprocess.run(
                prefix + arguments + output,
                capture_output=True,
                env=environment,
                timeout=self.manager.timeout_seconds,
                check=False,
            )

        try:
            result = extract(["-ss", f"{time_seconds:.6f}", "-accurate_seek", "-i", str(video)])
            if result.returncode != 0:
                result = extract(["-i", str(video), "-ss", f"{time_seconds:.6f}"])
            if result.returncode == 0 and not result.stdout:
                tail_seconds = max(0.25, 2 / frame_rate)
                result = extract(["-sseof", f"{-tail_seconds:.6f}", "-i", str(video), "-vf", "reverse"])
        except subprocess.TimeoutExpired as error:
            raise TimeoutError(f"Preview frame extraction exceeded the {self.manager.timeout_seconds}-second limit.") from error
        if result.returncode != 0 or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
            detail = result.stderr.decode("utf-8", errors="replace")[-1200:]
            raise RuntimeError(f"FFmpeg could not extract a frame at {time_seconds:.3f}s. {detail}")
        return result.stdout
