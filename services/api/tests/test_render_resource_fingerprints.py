"""Regression tests for process-local render identities and change-aware dependency snapshots."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from unittest.mock import Mock

import pytest

from app import render_identity as identity
from app import resource_fingerprints as resources


def test_compiler_memo_bypassed_by_env_and_uvicorn_reload(tmp_path, monkeypatch, request):
    compiler = tmp_path / "compiler.py"
    compiler.write_bytes(b"first\r\n")
    monkeypatch.setattr(identity, "__file__", str(tmp_path / "render_identity.py"))
    monkeypatch.setattr(identity.sys, "argv", ["uvicorn", "app.main:app"])
    for variable in ("MANIM_STUDIO_DEV_RELOAD", "UVICORN_RELOAD"):
        monkeypatch.delenv(variable, raising=False)
    identity._process_compiler_version.cache_clear()
    request.addfinalizer(identity._process_compiler_version.cache_clear)
    first = identity.compiler_version()
    assert first == "m2m.compiler.v1+" + identity.canonical_hash({"compiler.py": hashlib.sha256(b"first\n").hexdigest()})
    compiler.write_bytes(b"second")
    assert identity.compiler_version() == first
    monkeypatch.setenv("MANIM_STUDIO_DEV_RELOAD", "1")
    second = identity.compiler_version()
    assert second != first
    compiler.write_bytes(b"third")
    assert identity.compiler_version() not in (first, second)
    monkeypatch.delenv("MANIM_STUDIO_DEV_RELOAD")
    monkeypatch.setattr(identity.sys, "argv", ["uvicorn", "app.main:app", "--reload"])
    assert identity.compiler_version() != first


def test_executable_pair_reuses_version_and_hash_but_not_after_same_size_edit(tmp_path, monkeypatch):
    tool = tmp_path / "renderer"
    tool.write_bytes(b"one")
    monkeypatch.setattr(identity.shutil, "which", lambda *_args, **_kwargs: str(tool))
    run = Mock(side_effect=lambda name, *_args: Path(name).read_text() + "\nsecond line")
    monkeypatch.setattr(identity, "_run_tool", run)
    env = {"PATH": str(tmp_path)}
    old = tool.stat()
    first = identity._tool_identity("renderer", "--version", env)
    assert first == ("one", hashlib.sha256(b"one").hexdigest())
    assert identity._tool_identity("renderer", "--version", env) == first
    assert run.call_count == 1
    tool.write_bytes(b"two")
    os.utime(tool, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert identity._tool_identity("renderer", "--version", env) == ("two", hashlib.sha256(b"two").hexdigest())
    assert run.call_count == 2
    identity._tool_identity("renderer", "--version", {**env, "LANG": "C"})
    assert run.call_count == 3


@pytest.mark.skipif(os.name != "posix", reason="POSIX multi-call installation with symlink aliases")
def test_tool_version_runs_the_selected_command_name_not_its_symlink_target(tmp_path, monkeypatch):
    target = tmp_path / "pdftex"
    target.write_bytes(b"multicall")
    alias = tmp_path / "latex"
    alias.symlink_to(target)
    monkeypatch.setattr(identity.shutil, "which", lambda *_args, **_kwargs: str(alias))
    monkeypatch.setattr(identity, "_run_tool", lambda command, *_args: Path(command).name)
    assert identity._tool_identity("latex", "--version", {}) == ("latex", hashlib.sha256(b"multicall").hexdigest())


def test_replaced_file_empty_version_and_interrupted_probe_never_seed_stale_identity(tmp_path, monkeypatch):
    tool = tmp_path / "binary"
    tool.write_bytes(b"previous")
    old = resources._resource_stamp(tool)
    replacement = tmp_path / "next"
    replacement.write_bytes(b"new-file")
    replacement.replace(tool)
    with pytest.raises(OSError, match="changed"):
        resources._cached_resource_hash(tool, old)

    monkeypatch.setattr(identity.shutil, "which", lambda *_args, **_kwargs: str(tool))
    monkeypatch.setattr(identity, "_run_tool", lambda *_args: "")
    with pytest.raises(OSError, match="version"):
        identity._tool_identity("binary", "-version", {})

    def changing(*_args):
        tool.write_bytes(b"changed!")
        return "old version"

    monkeypatch.setattr(identity, "_run_tool", changing)
    with pytest.raises(OSError, match="changed"):
        identity._tool_identity("binary", "-version", {})
    monkeypatch.setattr(identity, "_run_tool", lambda *_args: "new version")
    assert identity._tool_identity("binary", "-version", {}) == ("new version", hashlib.sha256(b"changed!").hexdigest())


@pytest.fixture
def portable(monkeypatch):
    """Exercise the portable algorithm on NT too, supplying its kernel's real file ChangeTime."""
    monkeypatch.setattr(resources, "_groups", {})
    if os.name == "nt":
        state = resources._Inventory.state

        def native_state(path):
            value = state(path)
            if value is not None and stat.S_ISREG(value[0]):
                return value[0], resources._resource_stamp(path)
            return value

        monkeypatch.setattr(resources._Inventory, "state", staticmethod(native_state))

    def capture(directories=(), files=(), suffixes=None):
        return resources._portable_group((directories, files, suffixes), directories, files, suffixes)

    return capture


def test_snapshot_hit_skips_reenumeration_but_nested_content_and_membership_invalidate(tmp_path, portable, monkeypatch):
    root = tmp_path / "fonts"
    nested = root / "nested" / "deeper"
    nested.mkdir(parents=True)
    font = nested / "font.cfg"
    font.write_bytes(b"old")
    missing = tmp_path / "user.cfg"
    suffixes = frozenset({".cfg"})

    def capture():
        return portable((root,), (missing,), suffixes)

    first = capture()
    assert first == resources.resource_hashes({font, missing})
    with monkeypatch.context() as ctx:
        ctx.setattr(resources, "_tree_files", Mock(side_effect=AssertionError("rescanned")))
        ctx.setattr(resources, "_group_digest", Mock(side_effect=AssertionError("reserialized")))
        assert capture() == first

    old = font.stat()
    font.write_bytes(b"new")
    os.utime(font, ns=(old.st_atime_ns, old.st_mtime_ns))
    edited = capture()
    assert edited != first and edited == resources.resource_hashes({font, missing})
    another = nested / "second.cfg"
    another.write_bytes(b"another")
    added = capture()
    assert added != edited and added == resources.resource_hashes({font, another, missing})
    another.rename(nested / "ignored.txt")
    assert capture() == edited
    missing.write_bytes(b"new config")
    assert capture() != edited
    missing.unlink()
    assert capture() == edited
    font.unlink()
    assert capture() == resources.resource_hashes({missing})


def test_initially_missing_tree_and_unstable_snapshot_are_never_trusted(tmp_path, portable, monkeypatch):
    root = tmp_path / "not-yet-present"
    assert portable((root,)) == resources.resource_hashes(set())
    root.mkdir()
    created = root / "settings"
    created.write_bytes(b"data")
    with monkeypatch.context() as ctx:
        ctx.setattr(resources._Inventory, "unchanged", lambda _self: False)
        with pytest.raises(OSError, match="changed"):
            portable((root,))
    assert portable((root,)) == resources.resource_hashes({created})


@pytest.mark.skipif(os.name != "posix", reason="POSIX file links; Windows uses recursive change notifications")
def test_portable_tracks_external_link_becoming_a_file_and_rejects_linked_directories(tmp_path, portable):
    root = tmp_path / "tex"
    root.mkdir()
    target = tmp_path / "outside"
    link = root / "linked"
    link.symlink_to(target)
    assert portable((root,)) == resources.resource_hashes(set())
    target.write_bytes(b"font")
    assert portable((root,)) == resources.resource_hashes({link})
    target.unlink()
    target.mkdir()
    with pytest.raises(OSError, match="Linked resource directories"):
        portable((root,))
