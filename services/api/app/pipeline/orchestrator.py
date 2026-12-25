"""The AI animation pipeline: prompt -> storyboard (MSIR) -> blocks -> compile -> visual twin -> preview render ->
deterministic visual checks and GPT Vision -> targeted repair -> one candidate for review.

Every model output is validated, every edit goes through the registry and compiler, and repairs are bounded by
round counts and the run's model budget. The orchestrator only coordinates; the existing generator, corrective
repair, renderer, visual assessment and vision review do the work through injected tools, so it can be tested
without a model or Manim.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field, ValidationError

from ..ai import ProviderUnavailable
from ..compiler import compile_analysis
from ..ir import migrate_editor_scene
from ..registry import COMPONENT_BY_ID
from ..render_identity import ArtifactManifest
from ..retrieval.knowledge import evidence_package, knowledge_index
from ..schemas import (
    CompileResult,
    GenerateGraphRequest,
    GraphEdge,
    GraphGenerationResponse,
    GraphRequest,
    Position,
    RenderJobResponse,
    TimelineEvent,
    ValidationIssue,
)
from ..visual.vision_review import VisionReview
from .attribution import LAYOUT_TYPES, Attribution, attribute, clean_region, frame_candidates
from .lesson import (
    available_check_id,
    bind_claim,
    initial_claims,
    lesson_status,
    missing_presentation_objects,
    rejected_check_messages,
    settle_claims,
)
from .lesson import summary as lesson_summary
from .msir import MathStoryboard, MSIRClaim, StoryboardBeat, beat_prompt, later_presentation_objects, later_subject_claims
from .visual_twin import TwinReport, auto_fix, run_twin, to_issues

TERMINAL = {"succeeded", "failed", "cancelled"}
STOPPING = {408, 409, 429}


def _rejection_reason(detail: Any) -> str:
    """A short, model-readable reason from a generator rejection (issue list or message)."""
    if isinstance(detail, list):
        messages = [item.get("message", "") if isinstance(item, dict) else str(item) for item in detail]
        nodes = [item.get("nodeId") for item in detail if isinstance(item, dict) and item.get("nodeId")]
        text = "; ".join(message for message in messages if message)
        return f"{text} (blocks: {', '.join(dict.fromkeys(nodes))})" if nodes else text
    return " ".join(str(detail).split())


def _reraise_stop(error: Exception) -> None:
    if isinstance(error, HTTPException) and error.status_code in STOPPING:
        raise error
ADJUSTABLE = ("x", "y", "font_size", "radius", "width", "height", "side", "scale", "x_length", "y_length",
              "direction", "buff")


class PipelineRequest(GraphRequest):
    # Chosen by the client so a retried start finds the same run instead of creating a second one.
    run_id: UUID | None = Field(default=None, alias="runId")
    prompt: str = Field(min_length=5, max_length=1200)
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)


@dataclass
class PipelineTools:
    provider: Any
    generate: Callable[[GenerateGraphRequest], GraphGenerationResponse]
    local_repair: Callable[[GraphRequest, list[ValidationIssue], str], tuple[GraphRequest, str]]
    render: Callable[[GraphRequest, CompileResult, Any], str]
    job: Callable[[str], RenderJobResponse | None]
    manifest: Callable[[str], ArtifactManifest | None]
    visual_repair: Callable[[GraphRequest, ArtifactManifest, int], GraphRequest | None]
    vision: Callable[[ArtifactManifest, str], VisionReview | None] | None
    checkpoint: Callable[[str, dict[str, Any]], None]
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    # Cancels a render job; called when the run stops, times out or a render passes its deadline.
    cancel: Callable[[str], Any] | None = None


@dataclass
class PipelineOutcome:
    candidate: GraphRequest
    summary: str
    state: dict[str, Any]
    preview_job_id: str | None
    evidence_ids: list[str] = field(default_factory=list)
    retrieved: list[dict[str, Any]] = field(default_factory=list)


class Pipeline:
    def __init__(self, request: PipelineRequest, tools: PipelineTools, *, repair_rounds: int = 2,
                 render_deadline_seconds: float = 300) -> None:
        self.request = request
        self.tools = tools
        self.repair_rounds = max(0, repair_rounds)
        self.render_deadline_seconds = render_deadline_seconds
        # "renders" lists every preview job this run created, published as soon as each exists so Stop can cancel it.
        self.state: dict[str, Any] = {"stage": "storyboarding", "beats": [], "repairs": [], "autoFixes": [], "log": [],
                                      "renders": []}
        # Findings that drove a repair, re-checked on the confirming render.
        self.repair_targets: list[dict[str, Any]] = []
        self.scene = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
        self.authored = self.scene.model_copy(deep=True)
        self.authored_node_ids = {node.id for node in request.graph.nodes}
        self.evidence_ids: list[str] = []
        self.retrieved: dict[str, dict[str, Any]] = {}

    # -- bookkeeping -------------------------------------------------------------------------------------------
    def _enter(self, stage: str) -> float:
        self.state["stage"] = stage
        self.tools.checkpoint(stage, self.state)
        return self.tools.clock()

    def _log(self, stage: str, started: float, outcome: str, detail: str = "") -> None:
        self.state["log"].append({"stage": stage, "durationMs": round((self.tools.clock() - started) * 1000),
                                  "outcome": outcome, "detail": detail[:400]})

    def _analysis(self, scene: GraphRequest):
        return migrate_editor_scene(scene.graph, scene.timeline, scene.scene,
                                    project_id=self.request.project_id, scene_id=self.request.scene_id)

    def _repair_conflict(self, before: GraphRequest, after: GraphRequest) -> str | None:
        authored = self.authored
        if (after.scene != authored.scene
                or [node for node in after.graph.nodes if node.id in self.authored_node_ids] != authored.graph.nodes
                or _existing_items(authored.graph.edges, after.graph.edges) != authored.graph.edges
                or _existing_items(authored.timeline, after.timeline) != authored.timeline
                or [edge for edge in before.graph.edges if edge.target in self.authored_node_ids]
                != [edge for edge in after.graph.edges if edge.target in self.authored_node_ids]
                or [event for event in before.timeline if event.node_id in self.authored_node_ids]
                != [event for event in after.timeline if event.node_id in self.authored_node_ids]):
            return "The repair would change the original scene, blocks, wires or events."
        checks = [node for node in before.graph.nodes if node.component_id.startswith("control.verify")]
        check_ids = {node.id for node in checks}
        if ([node for node in after.graph.nodes if node.component_id.startswith("control.verify")] != checks
                or [edge for edge in before.graph.edges if edge.target in check_ids]
                != [edge for edge in after.graph.edges if edge.target in check_ids]):
            return "The repair would change a verification block or the inputs it checks."
        return None

    def _record_repair(self, stage: str, before: GraphRequest, candidate: GraphRequest, messages: list[str],
                       summary: str) -> bool:
        conflict = self._repair_conflict(before, candidate)
        if conflict:
            self.state["repairs"].append({"stage": stage, "outcome": "failed", "issues": messages, "detail": conflict})
            return False
        self.state["repairs"].append({"stage": stage, "outcome": "applied", "issues": messages, "summary": summary[:300]})
        return True

    def _repair(self, stage: str, scene: GraphRequest, issues: list[ValidationIssue]) -> GraphRequest | None:
        if not issues:
            return None
        try:
            repaired, summary = self.tools.local_repair(scene, issues, self.request.prompt)
        except (HTTPException, ProviderUnavailable, ValueError) as error:
            _reraise_stop(error)
            detail = error.detail if isinstance(error, HTTPException) else str(error)
            self.state["repairs"].append({"stage": stage, "outcome": "failed", "issues": [issue.message for issue in issues[:6]],
                                          "detail": str(detail)[:300]})
            return None
        return repaired if self._record_repair(stage, scene, repaired, [issue.message for issue in issues[:6]], summary) else None

    # -- stages ------------------------------------------------------------------------------------------------
    def storyboard(self) -> MathStoryboard:
        started = self._enter("storyboarding")
        existing = tuple(dict.fromkeys(node.component_id for node in self.scene.graph.nodes))
        matched = knowledge_index.generation_candidates(self.request.prompt, existing)
        for result in matched:
            self.retrieved.setdefault(result["component"]["id"], result)
        evidence = evidence_package(matched, limit=8)
        self.evidence_ids.extend(item["recordId"] for item in evidence)
        planner = getattr(self.tools.provider, "storyboard", None)
        if not callable(planner):
            raise HTTPException(status_code=503, detail="The configured model provider cannot plan storyboards.")
        try:
            raw = planner(self.request.prompt, [result["component"] for result in matched], evidence,
                          self.scene.scene.model_dump(mode="json", by_alias=True))
            storyboard = MathStoryboard.model_validate(raw).normalized()
        except ProviderUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except ValidationError as error:
            raise HTTPException(status_code=502, detail=f"The storyboard did not match MSIR: {error.errors()[0]['msg']}") from error
        self.state["storyboard"] = storyboard.model_dump(mode="json", by_alias=True)
        self._log("storyboarding", started, "ok", f"{len(storyboard.beats)} beats")
        return storyboard

    def lower(self, storyboard: MathStoryboard) -> None:
        started = self._enter("lowering")
        for index, beat in enumerate(storyboard.beats):
            beat_started = self.tools.clock()
            before_nodes = {node.id for node in self.scene.graph.nodes}
            before_events = {event.id for event in self.scene.timeline}
            # Check a later claim's subject while this beat can still create it. Its other evidence arrives later.
            subjects = [claim.model_copy(update={"object_ids": []}) for claim in later_subject_claims(storyboard, index)
                        if claim.check.subject_id not in before_nodes]
            future_objects = tuple(node_id for node_id in later_presentation_objects(storyboard, index)
                                   if node_id not in before_nodes)
            entry: dict[str, Any] = {"id": beat.id, "title": beat.title, "status": "lowering",
                                     "claims": initial_claims(beat), "checkFailures": []}
            self.state["beats"].append(entry)
            self.tools.checkpoint("lowering", self.state)
            result = None
            feedback = ""
            for attempt in range(2):
                # One retry per beat, telling the model why the first attempt was rejected.
                result = None
                prompt = beat_prompt(storyboard, index, limit=1200 - len(feedback)) + feedback
                request = GenerateGraphRequest(prompt=prompt, graph=self.scene.graph,
                                               timeline=self.scene.timeline, scene=self.scene.scene)
                try:
                    result = self.tools.generate(request)
                except HTTPException as error:
                    _reraise_stop(error)
                    reason = _rejection_reason(error.detail)
                    entry["checkFailures"].extend(rejected_check_messages(error.detail))
                    entry.update(status="failed", detail=reason[:300], attempts=attempt + 1)
                    feedback = f"\nThe previous attempt was rejected: {reason[:260]} Fix this and keep the other parts."
                    continue
                candidate = GraphRequest(graph=result.graph, timeline=result.timeline, scene=self.scene.scene)
                problem = self._missing_beat_activity(beat, candidate, before_events)
                if problem:
                    result = None
                    entry.update(status="failed", detail=problem, attempts=attempt + 1)
                    feedback = f"\nThe previous attempt was rejected: {problem}"
                    continue
                hidden = self._never_shown(result, before_nodes)
                entry["attempts"] = attempt + 1
                claim_gap = self._required_claim_gap([*beat.claims, *subjects], candidate)
                if not claim_gap and future_objects and (missing := missing_presentation_objects(candidate, future_objects)):
                    claim_gap = f"Create these missing objects in this beat for later required claims: {', '.join(missing)}."
                if (not hidden and not claim_gap) or attempt == 1:
                    # A second attempt that still hides objects is kept: its verified content beats dropping the beat.
                    if hidden:
                        entry["hiddenObjects"] = hidden
                    break
                reason = claim_gap or (f"These new objects are never shown: {', '.join(hidden)}. Give each one an introducing animation "
                                       "(animation.write for formulas and text, animation.create for shapes) with a timeline event in this beat.")
                feedback = f"\nThe previous attempt was rejected: {reason[:260]} Fix this and keep the other parts."
            entry["checkFailures"] = list(dict.fromkeys(entry["checkFailures"]))
            entry["durationMs"] = round((self.tools.clock() - beat_started) * 1000)
            if result is None:
                # A dropped beat is reported in the lesson status; later beats are still attempted.
                continue
            self.scene = GraphRequest(graph=result.graph, timeline=result.timeline, scene=self.scene.scene)
            self.evidence_ids.extend(result.evidence_ids)
            for item in result.retrieved_components:
                payload = item.model_dump(mode="json", by_alias=True)
                self.retrieved.setdefault(payload["component"]["id"], payload)
            new_events = [event for event in self.scene.timeline if event.id not in before_events]
            new_nodes = [node for node in self.scene.graph.nodes if node.id not in before_nodes]
            self._add_planned_checks(beat, entry["claims"])
            entry.update(status="lowered", summary=result.summary[:300], nodeIds=[node.id for node in new_nodes],
                         eventIds=[event.id for event in new_events],
                         start=min((event.start for event in new_events), default=None),
                         end=max((event.start + event.duration for event in new_events), default=None))
        lowered = sum(beat["status"] == "lowered" for beat in self.state["beats"])
        self._log("lowering", started, "ok" if lowered == len(storyboard.beats) else "partial",
                  f"{lowered}/{len(storyboard.beats)} beats lowered")
        if lowered == 0:
            reasons = "; ".join(beat.get("detail", "") for beat in self.state["beats"] if beat.get("detail"))
            raise HTTPException(status_code=422, detail=f"No storyboard beat could be built: {reasons}"[:600])

    def _missing_beat_activity(self, beat: StoryboardBeat, scene: GraphRequest, previous_events: set[str]) -> str | None:
        events = [event for event in scene.timeline if event.id not in previous_events]
        if not events:
            return "This beat has no scheduled event. Schedule the storyboard actions."
        if all(action.verb == "wait" for action in beat.actions):
            return None
        nodes = {node.id: node for node in scene.graph.nodes}
        if all(COMPONENT_BY_ID[nodes[event.node_id].component_id]["kind"] == "wait" for event in events):
            return "This beat only waits. Schedule the storyboard's reveals, moves or other actions before the hold."
        return None

    def _required_claim_gap(self, claims: Iterable[MSIRClaim], scene: GraphRequest) -> str:
        for claim in claims:
            if not claim.required or claim.check is None:
                continue
            try:
                binding = bind_claim(claim, scene)
            except ValueError as error:
                if "different statement" not in str(error) and not claim.check.incomplete_reason():
                    return f"Bind required claim {claim.id} ({claim.statement}). {error}"
            else:
                if binding.missing_object_ids:
                    missing = ", ".join(binding.missing_object_ids)
                    return f"Show these missing objects for required claim {claim.id}: {missing}."
        return ""

    def _never_shown(self, result: GraphGenerationResponse, before_nodes: set[str]) -> list[str]:
        """New objects in a generated beat that no animation ever shows (they would be invisible in the video)."""
        analysis = self._analysis(GraphRequest(graph=result.graph, timeline=result.timeline, scene=self.scene.scene))
        if analysis.ir is None:
            return []
        return list(dict.fromkeys(finding.node_id for finding in run_twin(analysis.ir).findings
                                  if finding.code == "twin.never_visible" and finding.node_id
                                  and finding.node_id not in before_nodes))

    def _add_planned_checks(self, beat: StoryboardBeat, claims: list[dict[str, Any]]) -> None:
        """Add the Verify Expression block planned for each claim that has no check yet.

        A check that would disprove its claim is not added: the claim is reported as disproved, and the scene stays
        renderable without inviting a repair to change the expected value. A check that does not validate is dropped and
        the claim says why.
        """
        right = max((node.position.x for node in self.scene.graph.nodes), default=0.0) + 280
        for model_claim, claim in zip(beat.claims, claims, strict=True):
            try:
                binding = bind_claim(model_claim, self.scene)
            except ValueError as error:
                claim["plannedCheckError"] = str(error)
                continue
            checks = sum(item.component_id.startswith("control.verify") for item in self.scene.graph.nodes)
            node = binding.node(available_check_id(model_claim, self.scene), Position(x=right, y=40.0 + 120 * checks))
            wire = binding.wire(node.id)
            candidate = self.scene.model_copy(update={"graph": self.scene.graph.model_copy(
                update={"nodes": [*self.scene.graph.nodes, node],
                        "edges": [*self.scene.graph.edges, wire] if wire else self.scene.graph.edges})})
            issues = [issue for issue in compile_analysis(self._analysis(candidate)).issues if issue.node_id == node.id]
            disproved = next((issue for issue in issues if issue.code == "math.disproved"), None)
            if disproved is not None:
                claim["rejectedCheck"] = f"{binding.check.summary()} is false: {disproved.message}"
            elif issues:
                claim["plannedCheckError"] = issues[0].message[:200]
            else:
                self.scene = candidate
                claim["checkNodeId"] = node.id

    def validate(self) -> CompileResult:
        started = self._enter("validating")
        for attempt in range(self.repair_rounds + 1):
            compiled = compile_analysis(self._analysis(self.scene))
            if compiled.valid and compiled.code:
                self.state["math"] = [finding.model_dump(mode="json", by_alias=True) for finding in compiled.math_findings]
                self._log("validating", started, "ok", f"compiled after {attempt} repair(s)")
                return compiled
            if attempt == self.repair_rounds or (repaired := self._repair("validating", self.scene, compiled.issues)) is None:
                break
            self.scene = repaired
        self._log("validating", started, "failed", "; ".join(issue.message for issue in compiled.issues[:3]))
        raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in compiled.issues])

    def simulate(self) -> TwinReport:
        started = self._enter("simulating")
        history = []
        report = self._twin(self.scene)
        for round_number in range(self.repair_rounds + 1):
            history.append({"round": round_number, "passed": report.passed,
                            "errors": sum(item.severity == "error" for item in report.findings)})
            self.state["twin"] = report.model_dump(mode="json", by_alias=True)
            self.state["twinHistory"] = history
            if report.passed or round_number == self.repair_rounds:
                break
            fixed, changes = auto_fix(self.scene, report, protected=self.authored_node_ids)
            if changes:
                candidate = fixed
            else:
                candidate = self._repair("simulating", self.scene, to_issues(report, self.scene))
                if candidate is None:
                    break
            # An edit that no longer validates is discarded, never allowed to end the run.
            candidate_analysis = self._analysis(candidate)
            if candidate_analysis.ir is None:
                break
            candidate_report = run_twin(candidate_analysis.ir)
            # Keep an edit only when it reduces the twin's errors and still compiles.
            if (sum(item.severity == "error" for item in candidate_report.findings)
                    < sum(item.severity == "error" for item in report.findings)
                    and not self._repair_conflict(self.scene, candidate)
                    and compile_analysis(candidate_analysis).valid):
                self.scene, report = candidate, candidate_report
                self.state["autoFixes"].extend(changes)
            else:
                break
        self._log("simulating", started, "passed" if report.passed else "findings",
                  f"{report.samples} samples, {len(report.findings)} findings, {len(report.gaps)} gaps")
        return report

    def _twin(self, scene: GraphRequest) -> TwinReport:
        analysis = self._analysis(scene)
        if analysis.ir is None:
            raise HTTPException(status_code=422, detail=[issue.model_dump(by_alias=True) for issue in analysis.validation.issues])
        return run_twin(analysis.ir)

    def preview(self) -> tuple[str | None, ArtifactManifest | None]:
        started = self._enter("rendering_preview")
        attempts = []
        for attempt in range(self.repair_rounds + 1):
            analysis = self._analysis(self.scene)
            compiled = compile_analysis(analysis)
            if not compiled.valid:
                break
            job_id = self.tools.render(self.scene, compiled, analysis)
            self.state["renders"].append(job_id)
            try:
                # Publish the job before waiting on it, so a Stop that arrives now can cancel it.
                self.tools.checkpoint("rendering_preview", self.state)
                job = self._wait(job_id)
            except BaseException:
                self._cancel(job_id)
                raise
            attempts.append({"jobId": job_id, "status": job.status if job else "timeout", "irDigest": compiled.ir_digest})
            self.state["preview"] = {"jobId": job_id, "status": attempts[-1]["status"], "attempts": attempts}
            self.tools.checkpoint("rendering_preview", self.state)
            if job and job.status == "succeeded":
                # The verified manifest can be stored a moment after the job reports success.
                manifest = self.tools.manifest(job_id)
                for _ in range(40):
                    if manifest is not None:
                        break
                    self.tools.checkpoint("rendering_preview", self.state)
                    self.tools.sleep(0.25)
                    manifest = self.tools.manifest(job_id)
                if manifest is None:
                    self.state["preview"]["detail"] = "The render succeeded but its verified manifest was not available."
                    self._log("rendering_preview", started, "failed", "verified manifest unavailable")
                    return None, None
                self._log("rendering_preview", started, "ok", f"attempt {attempt + 1}")
                return job_id, manifest
            runtime = [issue for issue in (job.diagnostics if job else []) if issue.node_id]
            if attempt == self.repair_rounds or (repaired := self._repair("rendering_preview", self.scene, runtime)) is None:
                break
            self.scene = repaired
        self._log("rendering_preview", started, "failed", attempts[-1]["status"] if attempts else "not compiled")
        return None, None

    def _wait(self, job_id: str) -> RenderJobResponse | None:
        """Wait for a render. A Stop or run timeout (raised by the checkpoint) propagates; the caller cancels the job."""
        deadline = self.tools.clock() + self.render_deadline_seconds
        job = self.tools.job(job_id)
        while job is not None and job.status not in TERMINAL and self.tools.clock() < deadline:
            self.tools.sleep(1.0)
            self.tools.checkpoint("rendering_preview", self.state)
            job = self.tools.job(job_id)
        if job is not None and job.status in TERMINAL:
            return job
        # Past the render deadline: do not leave the job running unowned.
        self._cancel(job_id)
        return None

    def _cancel(self, job_id: str) -> None:
        if self.tools.cancel is None:
            return
        try:
            self.tools.cancel(job_id)
        except Exception:  # cancellation is best effort; the run outcome is already decided
            pass

    def inspect(self, manifest: ArtifactManifest, storyboard: MathStoryboard) -> bool:
        """Apply deterministic visual repairs and vision findings. Returns True when the scene changed."""
        started = self._enter("inspecting")
        reviewed_scene = self.scene
        changed = False
        report = manifest.visual_report
        findings = report.findings if report else []
        self.state["visual"] = {"status": report.status if report else "unavailable",
                                "findings": [finding.model_dump(mode="json", by_alias=True) for finding in findings[:12]]}
        for index, _finding in enumerate(findings[:6]):
            repaired = self.tools.visual_repair(self.scene, manifest, index)
            if repaired is not None and self._record_repair(
                "inspecting", self.scene, repaired, [findings[index].message], "Deterministic visual repair from the rendered frames."
            ):
                self.scene = repaired
                self.repair_targets.append({"source": "visual", "code": findings[index].code, "nodeId": findings[index].node_id,
                                            "time": findings[index].time, "message": findings[index].message})
                changed = True
                break
        if self.tools.vision is None:
            self.state["vision"] = {"status": "skipped", "detail": "Vision review is turned off or no model is configured."}
        else:
            try:
                review = self.tools.vision(manifest, self._objective(storyboard))
            except (ProviderUnavailable, HTTPException, RuntimeError, ValueError) as error:
                _reraise_stop(error)
                detail = error.detail if isinstance(error, HTTPException) else str(error)
                self.state["vision"] = {"status": "failed", "detail": str(detail)[:300]}
                review = None
            if review is not None:
                self.state["vision"] = {"status": review.status, "model": review.model, "times": _frame_times(review),
                                        "issues": [issue.model_dump(mode="json", by_alias=True) for issue in review.issues]}
                issues, sources = self._vision_issues(review, manifest, reviewed_scene)
                if not changed and (repaired := self._repair("inspecting", self.scene, issues)) is not None:
                    self.scene = repaired
                    self.repair_targets.extend(sources)
                    changed = True
        self._log("inspecting", started, "changed" if changed else "ok")
        return changed

    def _vision_issues(self, review: VisionReview, manifest: ArtifactManifest,
                       scene: GraphRequest) -> tuple[list[ValidationIssue], list[dict[str, Any]]]:
        """Produce repair targets only where a reviewed frame identifies an editable subject."""
        from ..registry import COMPONENT_BY_ID

        nodes = {node.id: node for node in scene.graph.nodes}
        adjustable = {node.id: [name for name in ADJUSTABLE if name in COMPONENT_BY_ID[node.component_id]["parameters"]]
                      for node in scene.graph.nodes}
        unplaced_times = {item.time for item in review.issues if not item.node_id and item.type in LAYOUT_TYPES}
        ir = self._analysis(scene).ir if unplaced_times else None
        video = getattr(manifest, "verification", None)
        candidates = frame_candidates(ir, unplaced_times, getattr(manifest.visual_report, "samples", ()),
                                      (video.width, video.height) if video else None) if ir is not None else {}
        issues = []
        sources = []
        for index, item in enumerate(review.issues):
            if item.type not in LAYOUT_TYPES or item.severity == "low":
                continue
            if item.node_id:
                if item.node_id in self.authored_node_ids:
                    placement = Attribution("protected", "The review identified a block from the original scene.")
                elif item.node_id in nodes and adjustable[item.node_id]:
                    placement = Attribution("attributed", "The review identified this block.", node_ids=[item.node_id])
                else:
                    placement = Attribution("not_repairable", "The reported block has no adjustable layout parameters.")
            else:
                placement = attribute(item.type, clean_region(item.region), candidates.get(item.time, []),
                                      self.authored_node_ids, lambda node_id: bool(adjustable.get(node_id)))
            self.state["vision"]["issues"][index]["attribution"] = placement.record()
            for node_id in placement.node_ids:
                issues.append(ValidationIssue(code="parameter.layout", message=f"Vision review: {item.description}"[:400],
                                              nodeId=node_id, parameters=adjustable[node_id], start=item.time))
                sources.append({"source": "vision", "type": item.type, "nodeId": node_id,
                                "time": item.time, "message": item.description})
        return issues[:12], sources[:12]

    def recheck(self, manifest: ArtifactManifest | None, objective: str) -> None:
        """Check each finding that drove a repair against the confirming render: fixed, remains, or unchecked."""
        checks: list[dict[str, Any]] = []
        review: VisionReview | None = None
        review_error: str | None = None
        if manifest is not None and self.tools.vision is not None:
            try:
                review = self.tools.vision(manifest, objective)
            except (ProviderUnavailable, HTTPException, RuntimeError, ValueError) as error:
                _reraise_stop(error)
                review_error = str(error.detail if isinstance(error, HTTPException) else error)[:200]
            if review is not None:
                issues = [issue.model_dump(mode="json", by_alias=True) for issue in review.issues]
                unresolved = []
                if review.status != "inconclusive":
                    for previous in (self.state.get("vision") or {}).get("issues", []):
                        if previous["severity"] != "low" and not _sampled(getattr(review, "frames", None), previous["time"]):
                            unresolved.append({**previous, "unconfirmed": True})
                status = "needs_revision" if unresolved else review.status
                self.state["visionAfterRepair"] = {"status": status, "model": review.model, "times": _frame_times(review),
                                                    "issues": [*issues, *unresolved]}
            else:
                self.state["visionAfterRepair"] = {"status": "failed", "detail": review_error or "Review returned no result."}
        visual = manifest.visual_report.findings if manifest is not None and manifest.visual_report else []
        for target in self.repair_targets:
            check = {**target, "outcome": "unchecked", "detail": None}
            if manifest is None:
                check["detail"] = "The confirming render did not finish, so the repair could not be checked."
            elif target["source"] == "visual":
                remains = any(item.code == target["code"] and item.node_id == target["nodeId"] for item in visual)
                report = manifest.visual_report
                if remains:
                    check.update(outcome="remains", detail="The confirming render still shows this finding.")
                elif (report is None or report.status in {"partial", "not_run"}
                      or getattr(report, "omitted_findings", 0)
                      or not _sampled(getattr(report, "samples", None), target["time"])):
                    check["detail"] = "Visual checks did not cover the finding on the confirming render."
                else:
                    check.update(outcome="fixed", detail="The confirming render no longer shows this finding.")
            elif review is None or review.status == "inconclusive":
                check["detail"] = (f"The vision review of the confirming render failed: {review_error}" if review_error
                                   else "Vision review is not available for the confirming render.")
            else:
                remains = any(item.type == target["type"] and item.severity != "low"
                              and (item.node_id == target["nodeId"] or item.node_id is None)
                              for item in review.issues)
                if not remains and not _sampled(getattr(review, "frames", None), target["time"]):
                    check["detail"] = "Vision did not inspect the affected moment in the confirming render."
                    checks.append(check)
                    continue
                check["outcome"] = "remains" if remains else "fixed"
                check["detail"] = ("The vision review of the confirming render reports it again." if remains
                                   else "The vision review of the confirming render no longer reports it.")
            checks.append(check)
        self.state["repairChecks"] = checks

    def _objective(self, storyboard: MathStoryboard) -> str:
        return (f"{storyboard.learning_goal} " + " ".join(f"[{beat.title}] {beat.narration}" for beat in storyboard.beats))[:600]

    def run(self) -> PipelineOutcome:
        storyboard = self.storyboard()
        self.lower(storyboard)
        self.validate()
        self.simulate()
        job_id, manifest = self.preview()
        repaired = manifest is not None and self.inspect(manifest, storyboard)
        if repaired:
            # One confirming render of the repaired scene so the reviewed candidate has a matching preview.
            self.validate()
            job_id, manifest = self.preview()
            if manifest is not None:
                report = manifest.visual_report
                self.state["visualAfterRepair"] = {"status": report.status if report else "unavailable",
                                                   "findings": len(report.findings) if report else None}
            self.recheck(manifest, self._objective(storyboard))
        # Claims are settled against the scene being proposed (runtime repairs may have changed it after validation).
        final = compile_analysis(self._analysis(self.scene))
        report = manifest.visual_report if manifest is not None else None
        report_digest = getattr(report, "ir_digest", None)
        if report_digest is not None and report_digest != final.ir_digest:
            report = None
        settle_claims(storyboard, self.state["beats"], final.math_findings, self.scene, report)
        # The vision review of the preview being proposed: after a repair, the re-check's review of the confirming render.
        review = self.state.get("vision")
        after = self.state.get("visionAfterRepair")
        if repaired and after:
            review = after if after["status"] in {"clear", "needs_revision"} else {
                **after, "issues": (review or {}).get("issues", []),
            }
        self.state["lesson"] = lesson_status(storyboard, self.state["beats"], self.state.get("preview"), job_id, review)
        summary = lesson_summary(storyboard, self.state["beats"], self.state["lesson"])
        if self.state.get("twin") and not self.state["twin"]["passed"]:
            summary += "; visual twin still reports layout issues"
        return PipelineOutcome(candidate=self.scene, summary=summary[:500], state=self.state, preview_job_id=job_id,
                               evidence_ids=list(dict.fromkeys(self.evidence_ids))[:24],
                               retrieved=list(self.retrieved.values())[:24])


def _frame_times(review: VisionReview) -> list[float]:
    """The moments of the preview that the model was shown."""
    return sorted({frame.time for frame in getattr(review, "frames", None) or []})


def _existing_items[T: (GraphEdge, TimelineEvent)](original: list[T], candidate: list[T]) -> list[T]:
    ids = {item.id for item in original}
    return [item for item in candidate if item.id in ids]


def _sampled(frames, time: float) -> bool:
    return frames is None or any(abs(frame.time - time) <= 0.1 for frame in frames)
