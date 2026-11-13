"""Create a reviewable patch from a verified export finding."""
from __future__ import annotations

import math
import re
from collections.abc import Callable

from pydantic import Field

from ..graph_patches import (
    GraphPatch,
    GraphProposalReview,
    InvalidPatch,
    PatchApplication,
    PatchConflict,
    UpdateParameters,
    UpdateSceneSettings,
    VisualRepairSource,
    apply_graph_patch,
    editor_revision,
)
from ..ir import AnimationSceneIR, IRNode, migrate_editor_scene
from ..registry import COMPONENT_BY_ID
from ..render_identity import ArtifactManifest
from ..retrieval.knowledge import KnowledgeIndex
from ..schemas import GraphRequest, SceneConfig
from .contract import VisualFinding, VisualReport
from .layout import FRAMING_PADDING, viewport_factor


class VisualRepairRequest(GraphRequest):
    project_id: str = Field(alias="projectId", min_length=1, max_length=160)
    scene_id: str = Field(alias="sceneId", min_length=1, max_length=160)
    source_revision: str = Field(alias="sourceRevision", min_length=1, max_length=128)
    finding_index: int = Field(alias="findingIndex", ge=0, lt=24)


Bounds = tuple[float, float, float, float]
POSITIONED_LABELS = {"typography.text", "typography.formula", "typography.math_terms"}
PADDING = FRAMING_PADDING
_NATIVE_EVIDENCE = {"native_bounds", "pixels_and_native_label", "native_layout", "native_layout_and_estimate"}


def _same_finding(first: VisualFinding, second: VisualFinding) -> bool:
    first_ids = (first.node_id, first.related_node_id)
    second_ids = (second.node_id, second.related_node_id)
    return first.code == second.code and (first_ids == second_ids or
        (first.code == "visual.label_overlap" and first_ids == second_ids[::-1]))


def _check_candidate(source: VisualRepairSource, report: VisualReport) -> None:
    incomplete = "The candidate could not be checked against the original sampled frame."
    if report.ir_digest != source.candidate_ir_digest or report.omitted_findings:
        raise InvalidPatch(incomplete)
    finding = source.finding
    viewport = source.strategy == "viewport"
    if any(_same_finding(item, finding) or (viewport and item.node_id == finding.node_id
           and item.code in {"visual.offscreen", "visual.possible_clipping"}) for item in report.findings):
        raise InvalidPatch("The original finding still appears in the candidate samples.")

    def sample_at(time: float):
        return next((sample for sample in report.samples if abs(sample.time - time) < 1e-6), None)

    sample = sample_at(finding.time)
    if sample is None:
        raise InvalidPatch(incomplete)
    if viewport:
        target = finding.node_id
        if not target or target not in sample.framed_object_ids or not source.baseline_samples:
            raise InvalidPatch(incomplete)
        coverage = ("measured_object_ids", "framed_object_ids", "native_label_ids", "label_size_ids", "label_contrast_ids")
        for before in source.baseline_samples:
            after = sample_at(before.time)
            if after is None or any(not set(getattr(before, key)).issubset(getattr(after, key)) for key in coverage):
                raise InvalidPatch(incomplete)
            if target in before.measured_object_ids and target not in after.framed_object_ids:
                raise InvalidPatch(incomplete)
    else:
        checked = {"visual.label_small": sample.label_size_ids,
                   "visual.label_low_contrast": sample.label_contrast_ids}.get(finding.code, sample.native_label_ids)
        ids = {item for item in (finding.node_id, finding.related_node_id) if item}
        if not ids or not ids.issubset(checked):
            raise InvalidPatch(incomplete)

    for item in report.findings:
        affected = item.evidence in _NATIVE_EVIDENCE and source.changed_node_id in (item.node_id, item.related_node_id)
        if (viewport or affected) and not any(_same_finding(item, before) for before in source.baseline_findings):
            raise InvalidPatch(f"The candidate has a new visual finding. {item.message}")


def verify_visual_patch(request: PatchApplication, manifest_for: Callable[[str], ArtifactManifest | None],
                        knowledge: KnowledgeIndex) -> None:
    patch = request.patch
    markers = [item for item in patch.evidence_ids if item.startswith("render:") and ":visual:" in item]
    candidate_id = patch.visual_candidate_job_id
    if not markers and candidate_id is None:
        return
    match = re.fullmatch(r"render:([0-9a-f-]{36}):visual:([0-9]{1,2})", markers[0]) if len(markers) == 1 else None
    if match is None or request.project_id is None or request.scene_id is None:
        raise InvalidPatch("The visual repair needs one original render finding and its scene identity.")
    if candidate_id is None:
        raise InvalidPatch("Render and check the visual repair candidate before applying the patch.")
    if (patch.project_id, patch.scene_id) != (request.project_id, request.scene_id) or patch.base_revision != editor_revision(request):
        raise PatchConflict("The visual repair belongs to a different scene revision.")
    original_id, finding_index = match.groups()
    original = manifest_for(original_id)
    if original is None or original.job_id != original_id or original.revision is None or int(finding_index) >= 24:
        raise InvalidPatch("The original verified render finding is unavailable.")
    review = propose_visual_repair(VisualRepairRequest(
        graph=request.graph, timeline=request.timeline, scene=request.scene, projectId=request.project_id,
        sceneId=request.scene_id, sourceRevision=original.revision, findingIndex=int(finding_index),
    ), original, knowledge)
    source = review.visual_repair
    if source is None or patch.operations != review.patch.operations:
        raise InvalidPatch("The patch operations differ from the proposed visual repair.")
    verify_candidate_manifest(source, request.scene_id, str(candidate_id), manifest_for(str(candidate_id)))


def verify_candidate_manifest(source: VisualRepairSource, scene_id: str | None, candidate_id: str,
                              candidate: ArtifactManifest | None) -> None:
    if (candidate is None or candidate.job_id != candidate_id or not candidate.verification.decoded
            or candidate.scene_id != scene_id or candidate.revision != source.candidate_ir_digest
            or candidate.identity.ir_digest != source.candidate_ir_digest or candidate.visual_report is None):
        raise InvalidPatch("A verified candidate export for this visual repair is required.")
    _check_candidate(source, candidate.visual_report)


def _fit(bounds: Bounds, width: int, height: int) -> tuple[float, float]:
    left, top, right, bottom = bounds
    return (max(PADDING - left, min(0.0, width - PADDING - right)),
            max(PADDING - top, min(0.0, height - PADDING - bottom)))


def _separate(bounds: Bounds, other: Bounds) -> list[tuple[float, float]]:
    left, top, right, bottom = bounds
    return [(other[0] - right - PADDING, 0), (other[2] - left + PADDING, 0),
            (0, other[1] - bottom - PADDING), (0, other[3] - top + PADDING)]


def _translations(node: IRNode, bounds: Bounds, shifts: list[tuple[float, float]],
                  width: int, height: int, frame_width: float) -> list[tuple[float, str, dict[str, float]]]:
    left, top, right, bottom = bounds
    scale = frame_width / width
    definitions = COMPONENT_BY_ID[node.component_id]["parameters"]
    options = []
    for dx, dy in shifts:
        if (dx == 0 and dy == 0 or left + dx < PADDING - 1e-6 or top + dy < PADDING - 1e-6
                or right + dx > width - PADDING + 1e-6 or bottom + dy > height - PADDING + 1e-6):
            continue
        changes = {axis: round(float(node.parameters[axis]) + delta * scale, 6)
                   for axis, delta in (("x", dx), ("y", -dy)) if delta}
        if all(definitions[axis]["min"] <= value <= definitions[axis]["max"] for axis, value in changes.items()):
            options.append((math.hypot(dx, dy), node.id, changes))
    return options


def _contrasting_color(backdrop: str) -> str:
    rgb = [int(backdrop[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    luminance = sum(weight * (value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4)
                    for weight, value in zip((.2126, .7152, .0722), rgb))
    return "#ffffff" if 1.05 / (luminance + .05) >= (luminance + .05) / .05 else "#000000"


def _label_edit(request: VisualRepairRequest, manifest: ArtifactManifest, ir: AnimationSceneIR,
                finding: VisualFinding) -> tuple[UpdateParameters, str, list[str]]:
    nodes = {node.id: node for node in ir.nodes if node.component_id in POSITIONED_LABELS}
    first = nodes.get(finding.node_id)
    bounds = finding.bounds_px
    if first is None or bounds is None or finding.evidence not in {"native_bounds", "pixels_and_native_label"}:
        raise InvalidPatch("This finding needs a positioned Text or Math Formula block with native label evidence.")

    width, height = manifest.verification.width, manifest.verification.height
    node_id = first.id
    if finding.code in {"visual.label_clipping", "visual.offscreen", "visual.label_overlap"}:
        profile = SceneConfig.model_validate(manifest.identity.render_profile)
        if finding.code == "visual.label_overlap":
            other_bounds = finding.related_bounds_px
            if other_bounds is None:
                raise InvalidPatch("This overlap has no measured bounds for the other label.")
            choices = _translations(first, bounds, _separate(bounds, other_bounds), width, height, profile.frame_width)
            second = nodes.get(finding.related_node_id)
            if second is not None:
                choices.extend(_translations(second, other_bounds, _separate(other_bounds, bounds), width, height, profile.frame_width))
        else:
            choices = _translations(first, bounds, [_fit(bounds, width, height)], width, height, profile.frame_width)
        if not choices:
            raise InvalidPatch("No single position change fits the measured label inside the frame.")
        _, node_id, changes = min(choices, key=lambda option: (option[0], option[1]))
        reason = (f"Move {node_id} to separate the measured label bounds." if finding.code == "visual.label_overlap"
                  else f"Move {node_id} to bring its measured label bounds inside the frame.")
    elif finding.code == "visual.label_small":
        size = int(first.parameters["font_size"])
        maximum = COMPONENT_BY_ID[first.component_id]["parameters"]["font_size"]["max"]
        measured_height = bounds[3] - bounds[1]
        if measured_height <= 0 or size >= maximum:
            raise InvalidPatch("This block has no larger supported font size for the measured label.")
        changes = {"font_size": min(maximum, math.ceil(size * 14 / measured_height))}
        reason = f"Increase the font size of {node_id} based on its measured pixel height."
    elif finding.code == "visual.label_low_contrast" and finding.backdrop_color:
        color = _contrasting_color(finding.backdrop_color)
        if color.lower() == str(first.parameters["color"]).lower():
            raise InvalidPatch("The label already uses the strongest available color against this backdrop.")
        changes = {"color": color}
        reason = f"Change the label color of {node_id} against the measured backdrop."
    else:
        raise InvalidPatch("This visual finding has no supported one-block repair.")

    authored = next(node for node in request.graph.nodes if node.id == node_id)
    return UpdateParameters(node_id=node_id, parameters={**authored.parameters, **changes}), reason, [nodes[node_id].component_id]


def _viewport_edit(request: VisualRepairRequest, manifest: ArtifactManifest, ir: AnimationSceneIR,
                   report: VisualReport, finding: VisualFinding) -> tuple[UpdateParameters | UpdateSceneSettings, str, list[str]]:
    subject = next((node for node in ir.nodes if node.id == finding.node_id and node.behavior == "object"), None)
    width, height = manifest.verification.width, manifest.verification.height
    if (ir.backend.scene_class != "Scene" or subject is None or finding.evidence != "native_layout" or finding.bounds_px is None
            or min(width, height) <= 2 * PADDING):
        raise InvalidPatch("A wider camera frame requires measured geometry from a 2D Cairo export.")
    if report.omitted_findings or not any(sample.time == finding.time and subject.id in sample.measured_object_ids for sample in report.samples):
        raise InvalidPatch("The original export lacks the sampled evidence needed to check a camera change.")
    factor = viewport_factor(finding.bounds_px, width, height)
    if not math.isfinite(factor) or factor <= 1:
        raise InvalidPatch("The measured geometry does not require a wider camera frame.")
    profile = SceneConfig.model_validate(manifest.identity.render_profile)
    changes = {"frame_width": round(profile.frame_width * factor, 6), "frame_height": round(profile.frame_height * factor, 6)}
    camera = next((node for node in request.graph.nodes if node.component_id == "scene.configure_camera"), None)
    try:
        # Apply the same dimensions to the source that controls the effective frame.
        resized = SceneConfig.model_validate({**request.scene.model_dump(by_alias=True),
                                              "frameWidth": changes["frame_width"], "frameHeight": changes["frame_height"]})
    except ValueError as error:
        raise InvalidPatch("The required camera frame exceeds the supported dimensions.") from error
    edit = (UpdateParameters(node_id=camera.id, parameters={**camera.parameters, **changes}) if camera
            else UpdateSceneSettings(scene=resized))
    reason = f"Widen the camera frame by {(factor - 1) * 100:.1f}% to fit the measured bounds of {subject.id}."
    return edit, reason, ["scene.configure_camera", subject.component_id]


def propose_visual_repair(request: VisualRepairRequest, manifest: ArtifactManifest,
                          knowledge: KnowledgeIndex) -> GraphProposalReview:
    report = manifest.visual_report
    if (not manifest.verification.decoded or not report or not report.ir_digest
            or report.ir_digest != manifest.identity.ir_digest or not manifest.job_id):
        raise InvalidPatch("This export has no verified visual report for a repair.")
    if (manifest.scene_id != request.scene_id or manifest.revision != request.source_revision
            or (manifest.project_id is not None and manifest.project_id != request.project_id)):
        raise PatchConflict("This visual report belongs to a different scene revision.")
    analysis = migrate_editor_scene(request.graph, request.timeline, request.scene,
                                    project_id=manifest.project_id, scene_id=request.scene_id)
    ir = analysis.ir
    if ir is None or ir.digest() != report.ir_digest:
        raise PatchConflict("Render the current scene before requesting a visual repair.")
    if request.finding_index >= len(report.findings):
        raise InvalidPatch("This export has no finding at that index.")
    finding = report.findings[request.finding_index]
    viewport = finding.code == "visual.object_framing"
    edit, reason, components = (_viewport_edit(request, manifest, ir, report, finding) if viewport
                                else _label_edit(request, manifest, ir, finding))
    node_id = edit.node_id if isinstance(edit, UpdateParameters) else None
    evidence = knowledge.repair_evidence(components, {key: {finding.code} for key in components}, ir.backend.engine_version, limit=4)
    evidence_ids = [f"render:{manifest.job_id}:visual:{request.finding_index}", *(item["recordId"] for item in evidence)]
    patch = GraphPatch(base_revision=editor_revision(request), project_id=request.project_id, scene_id=request.scene_id,
                       operations=[edit], reason=reason, evidence_ids=evidence_ids)
    review = apply_graph_patch(PatchApplication(graph=request.graph, timeline=request.timeline, scene=request.scene,
                                               projectId=request.project_id, sceneId=request.scene_id, patch=patch))
    preview = migrate_editor_scene(review.graph, review.timeline, review.scene, scene_id=request.scene_id)
    if preview.ir is None:
        raise InvalidPatch("The candidate could not be prepared for a native render.")
    baseline = report.findings if viewport else [item for item in report.findings if node_id in (item.node_id, item.related_node_id)]
    return GraphProposalReview(**review.model_dump(by_alias=True), patch=patch, repairEvidence=evidence,
                               visualRepair=VisualRepairSource(jobId=manifest.job_id, finding=finding,
                                   candidateIrDigest=preview.ir.digest(), changedNodeId=node_id, baselineFindings=baseline,
                                   strategy="viewport" if viewport else "label", baselineSamples=report.samples if viewport else []))
