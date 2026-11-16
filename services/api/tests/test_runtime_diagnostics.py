from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.rendering import _runtime_diagnostics

JOB = "9619aa7c-d6a3-4273-af60-c755ca434bf6"
SOURCE_MAP = [
    {"startLine": 11, "endLine": 11, "nodeId": "axes", "operation": "axes", "parameters": ["x_min"]},
    {"startLine": 13, "endLine": 13, "nodeId": "parabola", "operation": "function_graph", "parameters": ["expression"]},
]


def job_dir(tmp_path: Path, log: str) -> Path:
    directory = tmp_path / "renders" / JOB
    directory.mkdir(parents=True)
    (directory / "source-map.json").write_text(json.dumps(SOURCE_MAP), encoding="utf-8")
    (directory / "render.log").write_text(log, encoding="utf-8")
    return directory


def rich_box(lines: list[str], width: int) -> str:
    """Draw lines the way Rich does in a traceback panel: fixed width, long lines folded onto the next row."""
    rows = []
    for line in lines:
        chunks = [line[index:index + width] for index in range(0, len(line), width)] or [""]
        rows.extend(f"│ {chunk.ljust(width)} │" for chunk in chunks)
    top = "┌" + " Traceback (most recent call last) ".center(width + 2, "─") + "┐"
    return "\n".join([top, *rows, "└" + "─" * (width + 2) + "┘"])


def traceback_lines(directory: Path) -> list[str]:
    return [
        r"C:\Python314\Lib\site-packages\manim\scene\scene.py:259 in render",
        "",
        f"{directory}\\scene.py:13 in construct",
        "",
        "> 13 │   │   obj_parabola = obj_axes.plot(lambda x: 1 / 0, x_range=[-2.2, 2.2])",
        "",
        r"C:\Python314\Lib\site-packages\manim\mobject\graphing\coordinate_systems.py:739 in <lambda>",
        "",
        f"{directory}\\scene.py:13 in <lambda>",
    ]


def finish(box: str) -> str:
    return f"Queued for rendering.\n{box}\nZeroDivisionError: division by zero\n\nRender failed: RuntimeError: ManimCE exited with code 1.\n"


def test_an_unwrapped_rich_frame_points_at_the_block(tmp_path):
    directory = job_dir(tmp_path, "")
    (directory / "render.log").write_text(finish(rich_box(traceback_lines(directory), 400)), encoding="utf-8")
    [issue] = _runtime_diagnostics(directory, directory / "render.log")
    assert issue.node_id == "parabola" and issue.source_line == 13
    assert issue.message == "Manim reported ZeroDivisionError at generated line 13."
    assert issue.parameters == ("expression",)


def test_a_frame_wrapped_anywhere_in_its_path_still_points_at_the_block(tmp_path):
    # The live failure: Rich folded the path between "...-af60-c" and "755ca434bf6\scene.py:13 in <lambda>".
    directory = job_dir(tmp_path, "")
    frame = f"{directory}\\scene.py:13 in <lambda>"
    suffix_at = frame.index(JOB.rsplit("-", 1)[-1])
    checked = 0
    for width in range(suffix_at - 2, len(frame) - 2):
        # Choose the box width so the fold lands at every position from the UUID suffix to "in".
        if width < 20:
            continue
        log = finish(rich_box(traceback_lines(directory), width))
        (directory / "render.log").write_text(log, encoding="utf-8")
        issues = _runtime_diagnostics(directory, directory / "render.log")
        assert [(issue.node_id, issue.source_line) for issue in issues] == [("parabola", 13)], f"width {width}"
        checked += 1
    assert checked > 20


def test_a_plain_python_traceback_points_at_the_block(tmp_path):
    directory = job_dir(tmp_path, "")
    log = finish("\n".join([
        "Traceback (most recent call last):",
        r'  File "C:\Python314\Lib\site-packages\manim\scene\scene.py", line 259, in render',
        f'  File "{directory}\\scene.py", line 13, in construct',
        "    obj_parabola = obj_axes.plot(lambda x: 1 / 0)",
    ]))
    (directory / "render.log").write_text(log, encoding="utf-8")
    [issue] = _runtime_diagnostics(directory, directory / "render.log")
    assert (issue.node_id, issue.source_line) == ("parabola", 13)


@pytest.mark.parametrize("log", [
    "Render failed: RuntimeError: ManimCE exited with code 1.\n",
    finish(rich_box([r"C:\Python314\Lib\site-packages\manim\scene\scene.py:259 in render"], 60)),
])
def test_no_diagnostic_without_a_frame_in_the_generated_scene(tmp_path, log):
    directory = job_dir(tmp_path, log)
    assert _runtime_diagnostics(directory, directory / "render.log") == []
