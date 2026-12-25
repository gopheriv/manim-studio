"""Cross-feature regressions at the local native-preview/worker trust boundaries."""
from __future__ import annotations

import hashlib
import io
import os
import threading
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import rendering
from app.account_context import account_id
from app.render_identity import RenderEnvironment, RenderIdentity
from app.rendering import preview
from app.rendering.models import _NATIVE_LOCK
from app.rendering.preview_sections import Clip, PreviewSections
from app.rendering.warm_pool import WarmPool, warm_job_key
from app.warm_native import ADMIT, READY, WarmJob

SOURCE = """from manim import *
import numpy as np
config.frame_rate = 12
class GeneratedScene(Scene):
    def construct(self):
        obj_circle = Circle()
        self.play(Create(obj_circle))
        self.wait(0.2)
"""


def digest(src: str) -> str:
    return hashlib.sha256(src.encode()).hexdigest()


def identity(src: str = SOURCE, *, backend: str = "cairo") -> RenderIdentity:
    environment = RenderEnvironment(
        fingerprint="e" * 64, engineVersion="0.21.0", cacheable=True, findings=[],
        dependencies={"renderer": backend, "manim": "0.21.0", "python": "test"},
        resources={key: digest(key) for key in ("manim", "userConfig", "backend", "environment")},
    )
    return RenderIdentity(irDigest=digest("ir"), sourceHash=digest(src), compilerVersion="compiler-1",
                          renderProfile={"quality": "preview", "frameRate": 12}, environment=environment)


@pytest.fixture
def local_config(tmp_path, monkeypatch):
    # No user's active config/data or account is ever consulted by a positive test.
    for name in ("HOME", "USERPROFILE", "APPDATA", "XDG_CONFIG_HOME"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("MANIM_STUDIO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MANIM_STUDIO_WARM_RENDERER", "1")
    monkeypatch.setenv("MANIM_STUDIO_PREVIEW_SECTIONS", "1")
    monkeypatch.setenv("MANIM_STUDIO_ACCESS_MODE", "local")
    monkeypatch.setenv("MANIM_STUDIO_ROLE", "studio")
    for name in ("MANIM_STUDIO_RENDER_SANDBOX", "MANIM_STUDIO_DEV_RELOAD", "UVICORN_RELOAD"):
        monkeypatch.delenv(name, raising=False)
    with_account = account_id.set(None)
    try:
        yield tmp_path
    finally:
        account_id.reset(with_account)


def test_warm_requires_matching_compiler_attestation_and_private_context(local_config):
    ident = identity()
    key = warm_job_key("local", ident, digest(SOURCE), local_config)
    assert key
    assert warm_job_key("local", ident, None, local_config) is None
    assert warm_job_key("local", ident, digest(SOURCE.replace("ircle", "irclE")), local_config) is None
    assert warm_job_key("local", ident, ident.source_hash, local_config, owned=True) is None
    assert not warm_job_key("local", identity(backend="opengl"), ident.source_hash, local_config)
    assert not warm_job_key("local", ident.model_copy(update={"ir_digest": None}), ident.source_hash, local_config)
    env = ident.environment.model_copy(update={"cacheable": False})
    assert not warm_job_key("local", ident.model_copy(update={"environment": env}), ident.source_hash, local_config)
    token = account_id.set("fixture-account")
    try:
        assert warm_job_key("local", ident, ident.source_hash, local_config) is None
    finally:
        account_id.reset(token)


@pytest.mark.parametrize(("queue", "setting", "value"), [
    ("worker", None, None), ("celery", None, None), ("remote", None, None),
    ("local", "MANIM_STUDIO_WARM_RENDERER", "0"), ("local", "MANIM_STUDIO_ACCESS_MODE", "hosted"),
    ("local", "MANIM_STUDIO_RENDER_SANDBOX", "required"), ("local", "MANIM_STUDIO_ROLE", "renderer"),
    ("local", "UVICORN_RELOAD", "true"),
])
def test_warm_excludes_non_private_or_unstable_modes(local_config, monkeypatch, queue, setting, value):
    if setting:
        monkeypatch.setenv(setting, value)
    ident = identity()
    assert warm_job_key(queue, ident, ident.source_hash, local_config) is None


@pytest.mark.parametrize("where", ["job", "user", "redirected"])
def test_local_or_redirected_manim_config_stays_cold(local_config, where):
    ident = identity()
    if where == "job":
        cfg = local_config / "manim.cfg"
    elif where == "user":
        cfg = Path.home() / ("AppData/Roaming/Manim/manim.cfg" if os.name == "nt" else ".config/manim/manim.cfg")
    else:
        cfg = Path(os.environ["APPDATA"] if os.name == "nt" else os.environ["XDG_CONFIG_HOME"])
        cfg = cfg / ("Manim" if os.name == "nt" else "manim") / "manim.cfg"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text("[CLI]\n", encoding="utf-8")
    assert warm_job_key("local", ident, ident.source_hash, local_config) is None


@pytest.mark.parametrize(("queue", "setting", "value", "attested", "scope", "backend", "sections", "warm"), [
    ("local", None, None, True, True, "cairo", True, True),
    ("local", None, None, True, False, "cairo", False, True),
    ("local", None, None, False, True, "cairo", False, False),
    ("local", None, None, True, True, "opengl", False, False),
    ("worker", None, None, True, True, "cairo", False, False),
    ("celery", None, None, True, True, "cairo", False, False),
    ("remote", None, None, True, True, "cairo", False, False),
    ("local", "MANIM_STUDIO_ACCESS_MODE", "hosted", True, True, "cairo", False, False),
    ("local", "MANIM_STUDIO_RENDER_SANDBOX", "required", True, True, "cairo", False, False),
    ("local", "MANIM_STUDIO_ROLE", "renderer", True, True, "cairo", False, False),
])
def test_preview_dispatch_never_crosses_execution_modes(
    local_config, monkeypatch, queue, setting, value, attested, scope, backend, sections, warm,
):
    if setting:
        monkeypatch.setenv(setting, value)
    selected = {}
    class InvocationReached(Exception):
        pass

    def capture(_code, _video, _entry, **options):
        selected.update(options)
        raise InvocationReached

    manager = SimpleNamespace(queue_mode=queue, timeout_seconds=5, preview_lock=threading.Lock(),
                              _render_preview_video=capture)
    renderer = preview.PreviewRenderer(manager)
    ident = identity(backend=backend)
    monkeypatch.setattr(rendering, "render_identity", lambda *a, **kw: ident)
    monkeypatch.setattr(preview, "preview_slot", lambda *_: nullcontext())
    with pytest.raises(InvocationReached):
        renderer.preview_frame(
            SOURCE, 0, renderer=backend, compiled_source_hash=ident.source_hash if attested else None,
            section_scope=("fixture-project", "fixture-scene") if scope else None,
        )
    assert bool(selected.get("warm_key")) is warm
    assert (selected.get("section_plan") is not None) is sections


def test_immutable_section_prefix_does_not_cross_scopes_or_identity(local_config):
    store = PreviewSections()
    ident = identity()
    scope = ("project-a", "scene")
    base = store.plan(SOURCE, ident, "account-a", scope)
    assert base is not None and len(base.keys) == 2
    clip = Clip(b"private validated segment", digest("private validated segment"))
    base.fresh[0] = clip
    store.publish(base)
    changed = SOURCE.replace("wait(0.2)", "wait(0.4)")
    after = store.plan(changed, identity(changed), "account-a", scope)
    assert after is not None and after.keys[0] == base.keys[0] and after.keys[1] != base.keys[1]
    assert after.reuse == {0: clip}
    for owner, space in [(None, scope), ("account-b", scope), ("account-a", ("project-b", "scene")),
                         ("account-a", ("project-a", "other-scene"))]:
        plan = store.plan(SOURCE, ident, owner, space)
        assert plan is not None and not plan.reuse
    for fields in [{"compiler_version": "other"}, {"asset_hashes": {"asset": digest("new")}},
                   {"render_profile": {"quality": "preview", "frameRate": 15}},
                   {"environment": ident.environment.model_copy(update={"fingerprint": "0" * 64})}]:
        plan = store.plan(SOURCE, ident.model_copy(update=fields), "account-a", scope)
        assert plan is not None and not plan.reuse
    capitalization_edit = SOURCE.replace("obj_circle", "obj_Circle")
    plan = store.plan(capitalization_edit, identity(capitalization_edit), "account-a", scope)
    assert plan is not None and not plan.reuse


def test_standby_is_single_use_and_closed_pools_are_not_repopulated(local_config, monkeypatch):
    from app.rendering import warm_pool

    ident = identity()
    key = warm_job_key("local", ident, ident.source_hash, local_config)
    process = Mock(stdin=io.StringIO(), stdout=io.StringIO(READY + "\n"))
    process.poll.return_value = None
    spawn = Mock(return_value=process)
    monkeypatch.setattr(warm_pool.subprocess, "Popen", spawn)
    monkeypatch.setattr(warm_pool, "capture_environment", lambda _: ident.environment)
    pool = WarmPool()
    published = threading.Event()
    original = pool._notice_ready

    def observed(seat):
        try:
            original(seat)
        finally:
            published.set()

    monkeypatch.setattr(pool, "_notice_ready", observed)
    pool.prime(key, {})
    assert published.wait(5) and pool.ready
    job = WarmJob(str(local_config), "media", ident.source_hash, "-ql", "plain", False, False)
    assert pool.take("other-environment", job, kind="preview") is None
    assert pool.take(key, job, kind="preview") is process
    assert process.stdin.getvalue().encode() == ADMIT.encode("ascii") + job.wire()
    assert pool.take(key, job, kind="preview") is None
    pool.close()
    pool.prime(key, {})
    assert spawn.call_count == 1


def test_timeout_reaps_dispatched_warm_preview_without_retry_or_publication(local_config, monkeypatch):
    process = Mock()
    process.poll.return_value = None
    pool = Mock()
    pool.take.return_value = process
    manager = SimpleNamespace(queue_mode="local", timeout_seconds=1, _renderer_environment=lambda: {},
                              _warm_pool=pool, _stop_supervised_render=Mock(), _terminate_process=Mock(),
                              _frame_capture_command=lambda command, *_: command)
    renderer = preview.PreviewRenderer(manager)
    clock = iter((0.0, 2.0))
    monkeypatch.setattr(preview, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    cold = Mock(side_effect=AssertionError("A dispatched job must not run again."))
    monkeypatch.setattr(rendering.subprocess, "Popen", cold)
    out = local_config / "output.mp4"
    with pytest.raises(TimeoutError):
        renderer.render_preview_video(SOURCE, out, local_config, reuse_native=False,
                                      warm_key="warm-environment", compiled_source_hash=digest(SOURCE))
    manager._stop_supervised_render.assert_called_once_with(process)
    manager._terminate_process.assert_not_called()
    pool.prime.assert_not_called()
    cold.assert_not_called()
    assert not out.exists() and not list(local_config.glob("native-*"))


def test_no_verified_partial_cache_entry_after_failed_video_verification(local_config, monkeypatch):
    manager = SimpleNamespace(queue_mode="local", timeout_seconds=5, preview_lock=threading.Lock())
    renderer = preview.PreviewRenderer(manager)
    ident = identity()
    contents = b"only a test sentinel"
    def complete(_code, destination, _entry, **options):
        plan = options["section_plan"]
        plan.fresh[0] = Clip(contents, hashlib.sha256(contents).hexdigest())
        destination.write_bytes(contents)
    manager._render_preview_video = complete
    monkeypatch.setattr(rendering, "render_identity", lambda *a, **kw: ident)
    monkeypatch.setattr(preview, "preview_slot", lambda *_: nullcontext())
    monkeypatch.setattr(rendering, "verify_video", Mock(side_effect=ValueError("decode was unsuccessful")))
    with pytest.raises(ValueError, match="decode was unsuccessful"):
        renderer.preview_frame(SOURCE, 0, compiled_source_hash=ident.source_hash, section_scope=("a", "b"))
    assert not renderer.sections.entries
    assert not list((local_config / "data").rglob("manifest.json"))
    assert not list((local_config / "data").rglob("output-*.mp4"))


def test_native_standby_rejects_changed_source_and_reaps_its_workspace(local_config):
    # Benign change of one scene duration after attestation, with no scene execution or network use.
    import importlib.metadata
    import subprocess
    import sys

    from app.render_identity import renderer_environment
    from app.warm_native import APP

    try:
        version = importlib.metadata.version("manim")
    except importlib.metadata.PackageNotFoundError:
        pytest.skip("native standby integration needs the pinned Manim installation")
    if version != "0.21.0":
        pytest.skip("native standby integration needs ManimCE 0.21.0")
    job_dir = local_config / "render"
    job_dir.mkdir()
    scratch = local_config / "scratch"
    scratch.mkdir()
    scene = job_dir / "scene.py"
    scene.write_bytes(SOURCE.encode())
    stamp = scene.stat()
    attested = hashlib.sha256(scene.read_bytes()).hexdigest()
    scene.write_bytes(SOURCE.replace("wait(0.2)", "wait(0.3)").encode())
    os.utime(scene, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    job = WarmJob(str(job_dir), "media", attested, "-ql", "plain", False, False)
    env = renderer_environment() | {k: str(scratch) for k in ("TEMP", "TMP", "TMPDIR")}
    with subprocess.Popen([sys.executable, str(APP / "render_supervisor.py"), "--standby", _NATIVE_LOCK, "30", "45"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                          cwd=APP, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0) as worker:
        try:
            worker.stdin.write(ADMIT.encode("ascii"))
            worker.stdin.flush()
            assert worker.stdout.readline().strip() == READY.encode()
            worker.stdin.write(job.wire())
            worker.stdin.flush()
            assert worker.wait(timeout=15) != 0
        finally:
            worker.stdin.close()
            worker.wait(timeout=15)
    assert "Compiled scene changed" in (job_dir / "render.log").read_text(encoding="utf-8")
    assert not list(job_dir.rglob("*.mp4")) and not list(scratch.glob("manim-standby-*"))


def test_interrupted_standby_reaps_child_before_native_lock_release(local_config, monkeypatch):
    """A recovery worker may claim the job as soon as this lock becomes available."""
    import importlib
    import sys
    import tempfile
    from contextlib import contextmanager

    from app.warm_native import APP

    monkeypatch.syspath_prepend(str(APP))
    supervisor = importlib.import_module("render_supervisor")
    events = []
    held = False
    reaped = False
    @contextmanager
    def native_lock(*_):
        nonlocal held
        held = True
        events.append("locked")
        try:
            yield True
        finally:
            events.append("unlocked")
            held = False

    def stop(_child):
        nonlocal reaped
        events.append("reaped while locked" if held else "reaped after unlock")
        reaped = True

    # The owner closes its real pipe just after the supervisor hands a benign job to the fake child.
    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "r", encoding="ascii") as reader, os.fdopen(write_fd, "wb", buffering=0) as owner:
        job = WarmJob(str(local_config), "media", digest(SOURCE), "-ql", "plain", False, False)
        owner.write(ADMIT.encode("ascii") + job.wire())
        child = Mock()
        child.poll.side_effect = lambda: 0 if reaped else None
        child.stdin.write.side_effect = lambda _line: owner.close()
        monkeypatch.setattr(sys, "stdin", reader)
        monkeypatch.setattr(tempfile, "tempdir", str(local_config))
        monkeypatch.setattr(supervisor, "cache_lock", native_lock)
        monkeypatch.setattr(supervisor.subprocess, "Popen", lambda *_a, **_k: child)
        monkeypatch.setattr(supervisor, "_stop_renderer", stop)
        assert supervisor._standby(_NATIVE_LOCK, 3, 5) != 0
    assert events == ["locked", "reaped while locked", "unlocked"]
