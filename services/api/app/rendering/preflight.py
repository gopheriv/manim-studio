"""What a scene needs and whether the renderer that will draw it has it, before a render slot is used."""
from __future__ import annotations

from typing import Any

from fastapi import HTTPException

from ..bypass import active_scene
from ..catalog.capabilities import CAIRO_ONLY_KINDS
from ..ir import compute_scene_requirements, typesets_formulas
from ..registry import COMPONENT_BY_ID
from ..remote_renderer import effective_default_backend, effective_default_formulas, renderer_role, target_capabilities
from ..schemas import (
    CompileResult,
    NodeGraph,
    PreviewFrameRequest,
    RenderRange,
    RenderRequest,
    SceneComplexity,
    SceneConfig,
    SceneRequirementsReport,
    TimelineEvent,
    ValidationIssue,
)
from .diagnostics import sandbox_required
from .progress import scene_plan

LATEX_ADVICE = ("Turn on built-in formulas, install LaTeX with dvisvgm (MiKTeX or TeX Live) on the computer that renders, "
                "or use a renderer that has LaTeX.")
FFMPEG_ADVICE = ("Install FFmpeg on the computer that renders (Windows: winget install Gyan.FFmpeg, macOS: brew install ffmpeg, "
                 "Linux: sudo apt install ffmpeg), then start Manim Studio again from a new terminal.")


def scene_requirements(graph: NodeGraph, timeline: list[TimelineEvent], scene: SceneConfig,
                       compiled: CompileResult | None = None) -> SceneRequirementsReport:
    """Which blocks need LaTeX, 3D or Cairo. With a compiled scene only the blocks it contains are listed."""
    graph, timeline = active_scene(graph, timeline)
    used = {entry.node_id for entry in compiled.source_map} if compiled is not None and compiled.source_map else None
    nodes = [(node, COMPONENT_BY_ID[node.component_id]) for node in graph.nodes
             if node.component_id in COMPONENT_BY_ID and (used is None or node.id in used)]
    needs = compute_scene_requirements([definition for _, definition in nodes], [node.parameters for node, _ in nodes])
    complexity = None
    if compiled is not None and compiled.code is not None:
        profile = (compiled.render_profile or scene).model_dump(by_alias=True)
        plan = scene_plan(compiled.code, compiled.source_map, {
            "renderProfile": profile, "timeline": [event.model_dump(by_alias=True) for event in timeline]})
        complexity = SceneComplexity(animations=plan.animations, seconds=round(plan.seconds, 3), frames=plan.frames,
                                     estimatedCairoSeconds=round(plan.estimated_seconds(), 1))
    return SceneRequirementsReport(
        needs3d=needs.needs_3d, needsMovingCamera=needs.needs_moving_camera, needsTex=needs.needs_tex,
        texNodeIds=[node.id for node, definition in nodes
                    if typesets_formulas(definition["kind"], definition.get("manimSymbols", ()), node.parameters)],
        unsupportedOpenglNodeIds=[node.id for node, definition in nodes if definition["kind"] in CAIRO_ONLY_KINDS],
        complexity=complexity)


def _issue(code: str, message: str, resolution: str, node_id: str | None = None) -> ValidationIssue:
    return ValidationIssue(code=code, message=message, resolution=resolution, nodeId=node_id)


def preflight_issues(graph: NodeGraph, needs: SceneRequirementsReport, *, backend: str, formulas: str,
                     capabilities: dict[str, Any] | None) -> list[ValidationIssue]:
    """Reasons why this renderer cannot draw this scene. `capabilities` is None when they are not known here."""
    names = {node.id: COMPONENT_BY_ID[node.component_id] for node in graph.nodes if node.component_id in COMPONENT_BY_ID}
    issues: list[ValidationIssue] = []
    if capabilities is not None and capabilities.get("ffmpeg") is False:
        issues.append(_issue("render.ffmpeg_missing", "Videos and still frames need FFmpeg, which this renderer does not have.",
                             FFMPEG_ADVICE))
    if backend == "opengl":
        if capabilities is not None and not capabilities.get("opengl"):
            reason = capabilities.get("openglDetail") or "no working OpenGL was found."
            issues.append(_issue("render.opengl_unavailable", f"The graphics card cannot be used on this renderer: {reason}",
                                 "Switch the renderer to Cairo, or update the graphics driver."))
        issues += [_issue("render.opengl_unsupported", f"{names[node_id]['name']}: {CAIRO_ONLY_KINDS[names[node_id]['kind']]}",
                          "Switch the renderer to Cairo, or remove this block.", node_id)
                   for node_id in needs.unsupported_opengl_node_ids]
    if formulas == "latex" and capabilities is not None and capabilities.get("tex") is False:
        issues += [_issue("render.tex_missing", f"{names[node_id]['name']} needs LaTeX, which this renderer does not have.",
                          LATEX_ADVICE, node_id) for node_id in needs.tex_node_ids]
    return issues


def resolve_backend(choice: str, needs: SceneRequirementsReport, capabilities: dict[str, Any] | None) -> str:
    """`auto` draws 3D scenes on a verified graphics card and everything else with Cairo."""
    if choice != "auto":
        return choice
    gpu = bool(capabilities and capabilities.get("opengl")) and needs.needs3d and not needs.unsupported_opengl_node_ids
    return "opengl" if gpu else "cairo"


MIN_RANGE_SECONDS = .1


def chosen_range(request: RenderRequest) -> RenderRange | None:
    """The part of the scene this request wants, or a 422 that says why there is nothing to render in it."""
    def refuse(message: str, resolution: str) -> HTTPException:
        issue = _issue("render.range_empty", message, resolution)
        return HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True)])

    part = request.render_range
    _, events = active_scene(request.graph, request.timeline)
    end = max((event.start + event.duration for event in events), default=0.0)
    if part is None:
        return None
    if sandbox_required():
        raise refuse("This server renders complete scenes only.", "Render the whole scene.")
    if part.start >= end:
        raise refuse(f"The range starts after the scene ends ({end:g} s).", "Choose a range inside the scene.")
    part = RenderRange(start=part.start, end=min(part.end, end))
    if part.end - part.start < MIN_RANGE_SECONDS:
        raise refuse("The range is too short to render.", f"Choose at least {MIN_RANGE_SECONDS} seconds.")
    return None if part.start == 0 and part.end == end else part


def choose_renderer(request: RenderRequest | PreviewFrameRequest, compiled: CompileResult) -> tuple[str, str]:
    """The backend and formula engine for this request, or a 422 that names every block the renderer cannot draw."""
    needs = scene_requirements(request.graph, request.timeline, request.scene, compiled)
    capabilities = target_capabilities()
    # A private renderer follows the editor, which leaves the usual choices out; its own settings do not apply.
    tex = capabilities.get("tex") if capabilities else None
    defaults = ("cairo", "latex") if renderer_role() else (effective_default_backend(), effective_default_formulas(tex))
    backend = resolve_backend(request.renderer_backend or defaults[0], needs, capabilities)
    formulas = request.formulas or defaults[1]
    issues = preflight_issues(request.graph, needs, backend=backend, formulas=formulas, capabilities=capabilities)
    if issues:
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in issues])
    return backend, formulas if needs.needs_tex else "latex"
