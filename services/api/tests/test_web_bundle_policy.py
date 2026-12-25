import runpy
from pathlib import Path

import pytest

VERIFY = runpy.run_path(str(Path(__file__).resolve().parents[3] / ".github/scripts/check_web_dompurify.py"))["verify"]
PIN = "3.5.1"


def locked(**extras):
    return {"lockfileVersion": 3, "packages": {"": {}, "apps/web": {}, **extras}}


def test_plain_text_viewer_needs_no_runtime_sanitizer(tmp_path: Path):
    (tmp_path / "index-hash.js").write_text("const value = 1;", encoding="utf-8")
    assert "no runtime DOMPurify" in VERIFY(tmp_path, locked(), PIN)


def test_empty_or_wrong_bundle_is_not_a_passing_release(tmp_path: Path):
    with pytest.raises(ValueError, match="Missing built"):
        VERIFY(tmp_path, locked(), PIN)


@pytest.mark.parametrize(("source", "packages", "failure"), [
    ("const value = 1;", {"node_modules/monaco-editor": {"version": "0.57.0"}}, "Monaco reintroduced"),
    ("self.MonacoEnvironment={};", {}, "Unexpected Monaco"),
    ("/* DOMPurify – unknown bundle layout */", {}, "Unrecognized DOMPurify"),
    ('x.version="3.5.1",x.removed=[]', {}, "Unexpected bundled DOMPurify"),
    ("0", {"node_modules/dompurify": {"version": "3.4.15"}}, "Unpinned DOMPurify"),
    ("0", {"node_modules/dompurify": {"version": PIN}}, "no copy was verified"),
    ('x.version="3.4.15",x.removed=[]', {"node_modules/dompurify": {"version": PIN}}, "Unexpected bundled DOMPurify"),
])
def test_runtime_policy_fails_closed(tmp_path: Path, source: str, packages: dict, failure: str):
    (tmp_path / "index-hash.js").write_text(source, encoding="utf-8")
    with pytest.raises(ValueError, match=failure):
        VERIFY(tmp_path, locked(**packages), PIN)


def test_each_shipped_copy_must_match_the_lock(tmp_path: Path):
    packages = locked(**{"node_modules/dompurify": {"version": PIN}})
    (tmp_path / "index-hash.js").write_text('x.version="3.5.1",x.removed=[]', encoding="utf-8")
    assert "all pinned to 3.5.1" in VERIFY(tmp_path, packages, PIN)
    (tmp_path / "lazy-hash.js").write_text("x.version='3.4.15';x.removed=[];", encoding="utf-8")
    with pytest.raises(ValueError, match="3.4.15 in lazy-hash.js"):
        VERIFY(tmp_path, packages, PIN)
