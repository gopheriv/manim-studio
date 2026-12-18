"""Pinned ManimCE 0.21 Cairo hooks for eligible local previews only (a one-scene child)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import sys
from contextlib import ExitStack
from importlib.machinery import SourceFileLoader
from pathlib import Path


def _override(stack: ExitStack, instance, method, replacement) -> None:
    # Per-instance, per-play only. Never replace a live renderer's simulation loop.
    old = vars(instance).get(method)
    setattr(instance, method, replacement)
    if old is None:
        stack.callback(delattr, instance, method)
    else:
        stack.callback(setattr, instance, method, old)


def verified_loader(source: Path, expected: str | None):
    """Return Manim's module provider bound to exactly the server-compiled source bytes.

    Manim normally opens a mutable filename at import. Delegate execution to its ordinary
    Python loader, but let that loader compile only our checked immutable bytes, never a pyc.
    """
    if source.name != "scene.py" or not expected or not re.fullmatch("[0-9a-f]{64}", expected):
        raise RuntimeError("Missing compiled preview source attestation")
    source = source.resolve(strict=True)
    code = source.read_text(encoding="utf-8").encode()
    if hashlib.sha256(code).hexdigest() != expected:
        raise RuntimeError("Compiled preview source changed during dispatch")

    class SnapshotLoader(SourceFileLoader):
        def get_code(self, fullname):
            return self.source_to_code(code, self.path)

    def get_module(path):
        if Path(path).resolve() != source:
            raise RuntimeError("Unexpected source in local section preview")
        name = "_manim_studio_verified_preview"
        loader = SnapshotLoader(name, str(source))
        spec = importlib.util.spec_from_file_location(name, source, loader=loader)
        if spec is None:
            raise RuntimeError("Could not load the verified preview")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        loader.exec_module(module)
        return module

    return get_module


def install(media: Path, source: Path, expected: str | None) -> None:
    from manim import Camera, Scene, config
    from manim.renderer.cairo_renderer import CairoRenderer
    from manim.scene.scene_file_writer import SceneFileWriter
    from manim.utils import module_ops

    module_ops.get_module = verified_loader(source, expected)

    media = media.resolve(strict=True)
    plan = json.loads((media / "section-plan.json").read_bytes())
    count = plan["count"]
    if type(count) is not int or not 1 < count <= 96:
        raise ValueError("Invalid local preview section count")
    hits: list[int] = []
    play, combine = CairoRenderer.play, SceneFileWriter.combine_to_movie

    def active(writer):
        return (config.disable_caching and config.format == "mp4" and not config.plugins and not config.save_sections
                and not config.save_last_frame and not config.dry_run and not writer.renderer._original_skipping_status
                and config.from_animation_number <= 0 and (config.upto_animation_number < 0 or math.isinf(config.upto_animation_number))
                and writer.partial_movie_directory.resolve().is_relative_to(media))

    def with_section(renderer, scene, *args, **kwargs):
        index, writer = renderer.num_plays, renderer.file_writer
        sha = plan["reuse"].get(str(index))
        if (index >= count or not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{64}", sha)
                or type(renderer.camera) is not Camera or type(scene).__bases__ != (Scene,) or not active(writer)):
            return play(renderer, scene, *args, **kwargs)
        incoming = media / f"section-{index}.bin"
        try:
            if incoming.is_symlink() or incoming.is_junction() or not incoming.is_file() or not 0 < incoming.stat().st_size <= 4 << 20:
                return play(renderer, scene, *args, **kwargs)
            with incoming.open("rb") as file:
                body = file.read((4 << 20) + 1)
        except OSError:
            return play(renderer, scene, *args, **kwargs)
        if len(body) > 4 << 20 or hashlib.sha256(body).hexdigest() != sha:
            return play(renderer, scene, *args, **kwargs)
        path = writer.partial_movie_directory / f"uncached_{index:05}.mp4"
        # A stage file must not pre-exist in the fresh, private attempt. Normal Manim output on failure.
        try:
            with path.open("xb") as file:
                file.write(body)
        except OSError:
            return play(renderer, scene, *args, **kwargs)

        def begin(allow_write, *unused, **options):
            if not allow_write or Path(writer.partial_movie_files[index]) != path:
                raise RuntimeError("Manim changed the expected partial movie path")

        def advance(_frame, num_frames=1):
            renderer.time += num_frames * (1 / renderer.camera.frame_rate)

        with ExitStack() as stack:
            _override(stack, writer, "begin_animation", begin)
            _override(stack, writer, "end_animation", lambda *a, **kw: None)
            _override(stack, renderer, "update_frame", lambda *a, **kw: None)
            _override(stack, renderer, "get_frame", lambda: None)
            _override(stack, renderer, "add_frame", advance)
            # In contrast to native hash-cache hits, skip_animations remains false. Move/Fade/Wait
            # advance their normal time grid, finish and cleanup; subsequent geometry is evaluated afresh.
            result = play(renderer, scene, *args, **kwargs)
        hits.append(index)
        return result

    def attest_and_combine(writer):
        files = writer.partial_movie_files
        records = [None] * count
        used = 0
        if active(writer) and len(files) == count:
            for i, name in enumerate(files):
                if not name:
                    continue
                path = Path(name)
                if (path.name != f"uncached_{i:05}.mp4" or path.is_symlink() or path.is_junction()
                        or not path.resolve().is_relative_to(media)):
                    continue
                size = path.stat().st_size
                if not 0 < size <= (4 << 20) or (i not in hits and used + size > (16 << 20)):
                    continue
                with path.open("rb") as file:
                    digest = hashlib.file_digest(file, "sha256").hexdigest()
                records[i] = [path.relative_to(media).as_posix(), digest]
                if i not in hits:
                    used += size
        result = combine(writer)
        (media / "section-result.json").write_text(json.dumps({"clips": records, "hits": hits, "sourceHash": expected}), encoding="utf-8")
        return result

    CairoRenderer.play = with_section
    SceneFileWriter.combine_to_movie = attest_and_combine
