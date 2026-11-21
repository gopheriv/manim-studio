"""Bind typed statements to the exact checks and sampled beat evidence for a proposed scene."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal

from ..registry import COMPONENT_BY_ID
from ..schemas import GraphEdge, GraphNode, GraphRequest, MathFinding, Position
from ..temporal import event_end
from ..visual.contract import VisualReport
from .msir import ClaimCheck, MathStoryboard, MSIRClaim, StoryboardBeat, check_node_id

ClaimOutcome = Literal["verified", "disproved", "unsupported", "skipped"]
OUTCOMES: tuple[ClaimOutcome, ...] = ("verified", "disproved", "unsupported", "skipped")
_FUNCTION = "geometry.function_graph"
_TANGENT = "plot.tangent_at_x"
_AREA = "plot.integral_area"
_LABELS = {"typography.text": "text", "typography.formula": "tex"}
_BINDING_KINDS = {
    "equivalent": {"equation", "identity"},
    "derivative": {"derivative"},
    "derivative_at": {"derivative"},
    "antiderivative": {"integral"},
    "definite_integral": {"integral"},
    "limit": {"limit"},
}


def _notation(value: str) -> str:
    """Ignore notation differences only where the tokens keep their mathematical meaning."""
    # Keep word boundaries, signs, grouping, case and the order of all mathematical tokens.
    value = value.strip().replace("−", "-").replace("^", "**")
    return re.sub(r"\s*([=+*/(),−-])\s*", r"\1", " ".join(value.split()))


def _parameters(node: GraphNode) -> dict[str, Any]:
    return {**{key: spec["default"] for key, spec in COMPONENT_BY_ID[node.component_id]["parameters"].items()},
            **node.parameters}


@dataclass(frozen=True)
class BoundCheck:
    check: ClaimCheck
    object_ids: tuple[str, ...]
    function_id: str | None
    missing_object_ids: tuple[str, ...]

    def node(self, node_id: str, position: Position) -> GraphNode:
        check = self.check
        parameters: dict[str, Any] = {
            "operation": check.operation, "expression": check.expression, "expected": check.expected,
            "allow_inconclusive": True,
        }
        if check.operation in {"limit", "derivative_at"}:
            parameters["point"] = check.point
        if check.operation == "limit":
            parameters["direction"] = check.direction or "both"
        if check.operation == "definite_integral":
            parameters.update(restrict_interval=True, interval=list(check.interval))
        return GraphNode(id=node_id, componentId="control.verify_expression", parameters=parameters, position=position)

    def wire(self, node_id: str) -> GraphEdge | None:
        if self.function_id is None:
            return None
        return GraphEdge(id=f"{node_id}-source", source=self.function_id, sourceHandle="expression",
                         target=node_id, targetHandle="function")


def missing_presentation_objects(scene: GraphRequest, object_ids: tuple[str, ...]) -> tuple[str, ...]:
    presentable = {node.id for node in scene.graph.nodes
                   if COMPONENT_BY_ID.get(node.component_id, {}).get("executionBehavior") == "object"}
    return tuple(node_id for node_id in object_ids if node_id not in presentable)


def bind_claim(claim: MSIRClaim, scene: GraphRequest) -> BoundCheck:
    """Require the canonical statement and inspect the inputs of the object the check represents."""
    check = claim.check
    if check is None:
        raise ValueError("No supported typed check was planned for this statement.")
    if error := check.incomplete_reason():
        raise ValueError(error)
    if claim.kind not in _BINDING_KINDS[check.operation] or _notation(claim.statement) != _notation(check.summary()):
        raise ValueError("The typed check tests a different statement.")
    nodes = {node.id: node for node in scene.graph.nodes}
    subject = nodes.get(check.subject_id or "")
    if subject is None or COMPONENT_BY_ID.get(subject.component_id, {}).get("executionBehavior") != "object":
        raise ValueError("No renderable scene block matches the claim's subject ID.")
    relevant = [subject.id, *claim.object_ids]
    values = _parameters(subject)
    function = None
    if check.operation == "derivative_at":
        if subject.component_id != _TANGENT or values["at_x"] != check.point:
            raise ValueError("Use a Tangent at x block at the claimed coordinate.")
        wires = [edge for edge in scene.graph.edges if edge.target == subject.id and edge.target_handle == "graph"]
        function = nodes.get(wires[0].source) if len(wires) == 1 else None
        if function is None or function.component_id != _FUNCTION:
            raise ValueError("Connect the tangent to the Function Graph it describes.")
        relevant.append(function.id)
    elif check.operation == "definite_integral":
        if (subject.component_id != _AREA or (values["left"], values["right"]) != check.interval
                or _notation(values["expression"]) != _notation(check.expression)):
            raise ValueError("Use an Area Under Curve block with the claimed expression and bounds.")
    elif subject.component_id == _FUNCTION and check.operation in {"derivative", "antiderivative", "limit"}:
        function = subject
        if check.operation == "limit":
            minimum, maximum = values["x_min"], values["x_max"]
            direction = check.direction or "both"
            point = check.point
            if not (minimum <= point <= maximum
                    and (direction == "right" or minimum < point)
                    and (direction == "left" or point < maximum)):
                raise ValueError("The plot does not show the claimed approach to the limit point.")
    elif check.operation == "limit":
        raise ValueError("Use a Function Graph of the exact expression as the subject of a limit.")
    elif label := _LABELS.get(subject.component_id):
        if _notation(values[label]) != _notation(check.summary()):
            raise ValueError("The linked label does not state the checked claim.")
    else:
        raise ValueError("The linked block cannot substantiate this type of claim.")
    if function is not None and _notation(_parameters(function)["expression"]) != _notation(check.expression):
        raise ValueError("The linked Function Graph plots a different expression.")
    object_ids = tuple(dict.fromkeys(relevant))
    return BoundCheck(check, object_ids, function.id if function else None, missing_presentation_objects(scene, object_ids))


def initial_claims(beat: StoryboardBeat) -> list[dict[str, Any]]:
    return [{"id": claim.id, "kind": claim.kind, "statement": claim.statement, "required": claim.required,
             "checkNodeId": None, "checkSummary": claim.check.summary() if claim.check else None,
             "outcome": "pending", "detail": None, "presentation": {"status": "pending", "objectIds": []}}
            for claim in beat.claims]


def available_check_id(claim: MSIRClaim, scene: GraphRequest) -> str:
    base = check_node_id(claim.id or "")
    occupied = {node.id for node in scene.graph.nodes}
    occupied.update(edge.id.removesuffix("-source") for edge in scene.graph.edges if edge.id.endswith("-source"))
    node_id, suffix = base, 0
    while node_id in occupied:
        suffix += 1
        node_id = f"{base}-typed-{suffix}"
    return node_id


def rejected_check_messages(detail: Any) -> list[str]:
    """Surface rejected checks as beat diagnostics without crediting them to a typed claim."""
    if not isinstance(detail, list):
        return []
    return [str(issue.get("message") or "A generated check was disproved.")[:300]
            for issue in detail if isinstance(issue, dict) and issue.get("code") == "math.disproved"]


def _presentation(binding: BoundCheck, scene: GraphRequest, entry: dict[str, Any],
                  report: VisualReport | None) -> dict[str, Any]:
    events = [event for event in scene.timeline if event.id in entry.get("eventIds", ())]
    object_ids = list(binding.object_ids)
    if binding.missing_object_ids:
        return {"status": "not_observed", "objectIds": object_ids, "missingObjectIds": list(binding.missing_object_ids)}
    if not events:
        return {"status": "unscheduled", "objectIds": object_ids}
    start, end = min(event.start for event in events), max(float(event_end(event)) for event in events)
    label_ids = {node.id for node in scene.graph.nodes if node.id in object_ids and node.component_id in _LABELS}
    if report is not None:
        for sample in getattr(report, "samples", ()):
            if (start <= sample.time < end and (set(object_ids) - label_ids) <= set(sample.framed_object_ids)
                    and (not label_ids or label_ids <= set(sample.label_size_ids))):
                return {"status": "observed", "objectIds": object_ids, "time": sample.time}
    return {"status": "not_observed", "objectIds": object_ids}


def settle_claims(storyboard: MathStoryboard, beats: list[dict[str, Any]], findings: list[MathFinding],
                  scene: GraphRequest, report: VisualReport | None) -> None:
    """Credit only checks whose final parameters and wires still represent the planned statement."""
    by_node = {finding.node_id: finding for finding in findings if finding.node_id}
    nodes = {node.id: node for node in scene.graph.nodes}
    for beat, entry in zip(storyboard.beats, beats, strict=True):
        for model_claim, claim in zip(beat.claims, entry["claims"], strict=True):
            if entry["status"] != "lowered":
                claim.update(outcome="skipped", detail="The beat that makes this claim was not built.",
                             presentation={"status": "skipped", "objectIds": []})
                continue
            try:
                binding = bind_claim(model_claim, scene)
            except ValueError as error:
                claim.update(outcome="unsupported", detail=str(error), presentation={"status": "unbound", "objectIds": []})
                continue
            claim["presentation"] = _presentation(binding, scene, entry, report)
            node_id = claim["checkNodeId"]
            node = nodes.get(node_id)
            incoming = [edge for edge in scene.graph.edges if edge.target == node_id]
            expected_wire = binding.wire(node_id) if node_id else None
            matched = (node is not None and node == binding.node(node.id, node.position)
                       and incoming == ([expected_wire] if expected_wire else []))
            finding = by_node.get(node_id) if matched else None
            if finding and finding.status in {"verified", "disproved"}:
                claim.update(outcome=finding.status, detail=(finding.counterexample or finding.message)[:300])
            elif node_id is None and claim.get("rejectedCheck"):
                claim.update(outcome="disproved", detail=claim["rejectedCheck"])
            else:
                claim.update(outcome="unsupported", detail=(
                    finding.message if finding else claim.get("plannedCheckError") or "The final graph has no matching check."))


def lesson_status(storyboard: MathStoryboard, beats: list[dict[str, Any]], preview: dict[str, Any] | None,
                  preview_job_id: str | None, review: dict[str, Any] | None = None) -> dict[str, Any]:
    problems: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    built = sum(entry["status"] == "lowered" for entry in beats)
    for beat, entry in zip(storyboard.beats, beats, strict=True):
        if entry["status"] != "lowered" or not entry.get("eventIds"):
            problems.append({"kind": "beat_dropped", "beatId": beat.id, "title": beat.title,
                             "detail": entry.get("detail") or "The beat has no scheduled activity."})
        for claim in entry["claims"]:
            counts[claim["outcome"]] += 1
            context = {"beatId": beat.id, "claimId": claim["id"], "statement": claim["statement"]}
            if claim["outcome"] == "disproved":
                problems.append({"kind": "check_failed", **context, "detail": claim["detail"]})
            elif claim["required"] and claim["outcome"] == "unsupported":
                problems.append({"kind": "claim_unverified", **context, "detail": claim["detail"]})
            elif claim["required"] and claim["outcome"] == "verified" and claim["presentation"]["status"] != "observed":
                missing = claim["presentation"].get("missingObjectIds")
                detail = (f"These planned objects are missing or cannot appear in the preview: {', '.join(missing)}."
                          if missing else "The bound objects were not confirmed together in a frame in this beat.")
                problems.append({"kind": "claim_unseen", **context, "detail": detail})
        for message in entry.get("checkFailures", []):
            problems.append({"kind": "check_failed", "beatId": beat.id, "claimId": None, "statement": None, "detail": message})
    if not any(claim.required for beat in storyboard.beats for claim in beat.claims):
        problems.append({"kind": "claim_plan_missing", "detail": "The storyboard has no required mathematical claims."})
    if preview_job_id is None:
        status = (preview or {}).get("status") or "not rendered"
        problems.append({"kind": "preview_missing", "detail": f"No preview of the proposed scene ({status})."})
    partial = bool(problems)
    visual_status = (review or {}).get("status") or "not_run"
    if visual_status in {"failed", "inconclusive"}:
        problems.append({"kind": "visual_review_unconfirmed",
                         "detail": (review or {}).get("detail") or "The reviewer could not confirm the preview."})
    for issue in (review or {}).get("issues", []):
        if issue.get("severity") == "high":
            problems.append({"kind": "review_flagged", "source": "vision", "nodeId": issue.get("nodeId"),
                             "type": issue.get("type"), "time": issue.get("time"),
                             "detail": str(issue.get("description") or "The vision review flagged this frame.")[:300]})
    return {"status": "partial" if partial else "flagged" if problems else "complete", "problems": problems,
            "beats": {"built": built, "planned": len(storyboard.beats)},
            "visualReview": visual_status,
            "claims": {outcome: counts.get(outcome, 0) for outcome in OUTCOMES}}


def summary(storyboard: MathStoryboard, beats: list[dict[str, Any]], lesson: dict[str, Any]) -> str:
    built = sum(entry["status"] == "lowered" for entry in beats)
    counts = lesson["claims"]
    text = f"{storyboard.title}: {built} of {len(storyboard.beats)} beats built"
    if any(counts.values()):
        text += (f"; claims {counts['verified']} verified, {counts['disproved']} disproved, "
                 f"{counts['unsupported']} not checked, {counts['skipped']} skipped")
    if lesson["status"] != "complete":
        kinds = Counter(problem["kind"] for problem in lesson["problems"])
        labels = {"beat_dropped": "beat(s) not built", "check_failed": "check(s) failed",
                  "claim_unverified": "required claim(s) unverified", "claim_unseen": "required claim(s) not observed",
                  "review_flagged": "review finding(s) open"}
        parts = [f"{kinds[key]} {label}" for key, label in labels.items() if kinds[key]]
        if kinds["claim_plan_missing"]:
            parts.append("no required mathematical claims")
        if kinds["preview_missing"]:
            parts.append("no preview")
        if kinds["visual_review_unconfirmed"]:
            parts.append("preview review unconfirmed")
        prefix = "Partial lesson. " if lesson["status"] == "partial" else "Needs review. "
        text = prefix + text + "; " + ", ".join(parts)
    return text
