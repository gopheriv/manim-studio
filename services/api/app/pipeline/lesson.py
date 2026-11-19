"""Claim and lesson outcomes for an AI pipeline run.

A storyboard claim is reported as verified only when the verification block that tests it is in the final scene and the
compiler's check proves it. Every other case is reported for what it is:

- ``disproved``: the check that tests the claim found it false, in the final scene or in an attempt the generator rejected;
- ``unsupported``: the beat was built but nothing in the scene decides the claim (no check fits, or the check was
  inconclusive);
- ``skipped``: the beat that makes the claim was not built.

A lesson is ``partial`` when a beat was dropped, a check failed or the preview is missing, and lists each problem
separately, so they are never conflated. A lesson with none of these whose final vision review still reports a
high-severity finding is ``flagged`` (needs review). Otherwise it is ``complete``.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Literal

from ..schemas import GraphNode, MathFinding
from .msir import MathStoryboard, MSIRClaim, StoryboardBeat, check_node_id

ClaimOutcome = Literal["verified", "disproved", "unsupported", "skipped"]
OUTCOMES: tuple[ClaimOutcome, ...] = ("verified", "disproved", "unsupported", "skipped")
_EXPRESSION = "control.verify_expression"

# Verification blocks that can test a claim of each kind. A claim of kind "other" is credited to a check only by name.
CHECKS_BY_KIND: dict[str, frozenset[str]] = {
    "derivative": frozenset({_EXPRESSION, "control.verify_tangent"}),
    "integral": frozenset({_EXPRESSION}),
    "limit": frozenset({_EXPRESSION}),
    "equation": frozenset({_EXPRESSION, "control.verify_tangent", "control.verify_point"}),
    "identity": frozenset({_EXPRESSION}),
    "matrix": frozenset({"control.verify_matrix"}),
    "point": frozenset({"control.verify_point", "control.verify_tangent"}),
    "physics": frozenset({"control.verify_force", "control.verify_path_position"}),
}


def _named_for(node_id: str, claim_id: str | None) -> bool:
    """Whether a node carries the ID asked for a claim's check (the generator may append "-<n>" to avoid a clash)."""
    wanted = check_node_id(claim_id or "")
    return node_id == wanted or node_id.startswith(f"{wanted}-")


def _can_test(component_id: str, kind: str) -> bool:
    return component_id in CHECKS_BY_KIND.get(kind, ())


def initial_claims(beat: StoryboardBeat) -> list[dict[str, Any]]:
    return [{"id": claim.id, "kind": claim.kind, "statement": claim.statement, "checkNodeId": None,
             "checkSummary": claim.check.summary() if claim.check else None, "outcome": "pending", "detail": None}
            for claim in beat.claims]


def planned_check_node(claim: MSIRClaim, position: dict[str, float]) -> GraphNode:
    """The Verify Expression block for a claim's planned check, named for the claim."""
    check = claim.check
    assert check is not None
    parameters: dict[str, Any] = {"operation": check.operation, "expression": check.expression, "expected": check.expected,
                                  # An undecided check reports the claim as not checked instead of making the scene invalid.
                                  "allow_inconclusive": True}
    if check.operation == "limit":
        parameters.update(point=check.point if check.point is not None else 0, direction=check.direction or "both")
    return GraphNode.model_validate({"id": check_node_id(claim.id or ""), "componentId": _EXPRESSION,
                                     "parameters": parameters, "position": position})


def link_claims(beat: StoryboardBeat, claims: list[dict[str, Any]], new_nodes: list[GraphNode]) -> None:
    """Link each claim to the verification block added for it.

    By the requested node ID first. Otherwise only by an unambiguous match of kind: the block is the only remaining check
    that can test the claim, and the claim is the only remaining claim the block can test. When a check could test two
    claims (say a tangent check at x = 1 and the claims "f'(x) = 2x" and "f'(1) = 2"), it is credited to neither, so a
    claim is never reported as verified by a check that tests another claim. Such claims note the checks in question.
    """
    checks = [node for node in new_nodes if node.component_id.startswith("control.verify")]
    used: set[str] = set()
    for claim in claims:
        claim["checkNodeId"] = None
        claim.pop("ambiguousChecks", None)
        match = next((node for node in checks if node.id not in used and _named_for(node.id, claim["id"])), None)
        if match is not None:
            claim["checkNodeId"] = match.id
            used.add(match.id)
    open_claims = [claim for claim in claims if claim["checkNodeId"] is None]
    open_checks = [node for node in checks if node.id not in used]
    for claim in open_claims:
        fits = [node for node in open_checks if _can_test(node.component_id, claim["kind"])]
        if len(fits) == 1 and sum(_can_test(fits[0].component_id, other["kind"]) for other in open_claims) == 1:
            claim["checkNodeId"] = fits[0].id
        elif fits:
            claim["ambiguousChecks"] = [node.id for node in fits]


def record_rejected_checks(beat: StoryboardBeat, claims: list[dict[str, Any]], detail: Any,
                           unassigned: list[str]) -> None:
    """Keep the evidence of checks that disproved a claim in an attempt the generator rejected.

    A failing check is attributed to a claim only when its node ID names that claim, or the beat makes a single claim.
    Anything else is kept as an unassigned check failure for the beat, never guessed onto a claim.
    """
    if not isinstance(detail, list):
        return
    for item in detail:
        if not isinstance(item, dict) or item.get("code") != "math.disproved":
            continue
        node_id = str(item.get("nodeId") or "")
        message = str(item.get("message") or "The check found the claim false.")[:300]
        claim = next((entry for entry in claims if _named_for(node_id, entry["id"])), None)
        if claim is None and len(claims) == 1:
            claim = claims[0]
        if claim is None:
            unassigned.append(message)
        else:
            claim["rejectedCheck"] = message


def settle_claims(storyboard: MathStoryboard, beats: list[dict[str, Any]], findings: list[MathFinding],
                  scene_node_ids: set[str]) -> None:
    """Give every claim its final outcome from the final scene's check results."""
    by_node = {finding.node_id: finding for finding in findings if finding.node_id}
    states = {entry["id"]: entry for entry in beats}
    for beat in storyboard.beats:
        entry = states.get(beat.id)
        if entry is None:
            continue
        built = entry.get("status") == "lowered"
        for claim in entry.setdefault("claims", initial_claims(beat)):
            rejected = claim.get("rejectedCheck")
            node_id = claim.get("checkNodeId")
            finding = by_node.get(node_id) if built and node_id in scene_node_ids else None
            checked = f"Checked {claim['checkSummary']}: " if claim.get("checkSummary") and node_id == check_node_id(claim["id"]) else ""
            if finding is not None and finding.status == "verified":
                claim["outcome"] = "verified"
                claim["detail"] = f"{checked}{finding.message}"[:300]
            elif finding is not None and finding.status == "disproved":
                claim["outcome"] = "disproved"
                claim["detail"] = (finding.counterexample or finding.message)[:300]
            elif rejected:
                claim["outcome"] = "disproved"
                claim["detail"] = f"A check in a rejected attempt found it false: {rejected}"[:300]
            elif not built:
                claim["outcome"] = "skipped"
                claim["detail"] = "The beat that makes this claim was not built."
            elif finding is not None:
                claim["outcome"] = "unsupported"
                claim["detail"] = f"The check could not decide ({finding.status}): {finding.message}"[:300]
            elif claim.get("plannedCheckError"):
                claim["outcome"] = "unsupported"
                claim["detail"] = f"The planned check {claim['checkSummary']} could not be built: {claim['plannedCheckError']}"[:300]
            elif claim.get("ambiguousChecks"):
                claim["outcome"] = "unsupported"
                claim["detail"] = (f"Not credited: {', '.join(claim['ambiguousChecks'])} could test this claim or another "
                                   f"claim of the beat, and only a check named {check_node_id(claim['id'])} is credited "
                                   "when that is unclear.")[:300]
            else:
                claim["outcome"] = "unsupported"
                claim["detail"] = "No verification block in the scene tests this claim."


def lesson_status(storyboard: MathStoryboard, beats: list[dict[str, Any]], preview: dict[str, Any] | None,
                  preview_job_id: str | None, review: dict[str, Any] | None = None) -> dict[str, Any]:
    """``review`` is the vision review of the preview being proposed, when there is one."""
    problems: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    states = {entry["id"]: entry for entry in beats}
    for beat in storyboard.beats:
        entry = states.get(beat.id, {"status": "failed", "claims": []})
        if entry.get("status") != "lowered":
            problems.append({"kind": "beat_dropped", "beatId": beat.id, "title": beat.title,
                             "detail": entry.get("detail") or "The beat could not be built."})
        for claim in entry.get("claims", []):
            counts[claim["outcome"]] += 1
            if claim["outcome"] == "disproved":
                problems.append({"kind": "check_failed", "beatId": beat.id, "claimId": claim["id"],
                                 "statement": claim["statement"], "detail": claim["detail"]})
        for message in entry.get("checkFailures", []):
            problems.append({"kind": "check_failed", "beatId": beat.id, "claimId": None, "statement": None, "detail": message})
    if preview_job_id is None:
        status = (preview or {}).get("status") or "not rendered"
        problems.append({"kind": "preview_missing", "detail": f"No preview of the proposed scene ({status})."})
    partial = bool(problems)
    for issue in (review or {}).get("issues", []):
        if issue.get("severity") == "high":
            problems.append({"kind": "review_flagged", "source": "vision", "nodeId": issue.get("nodeId"),
                             "type": issue.get("type"), "time": issue.get("time"),
                             "detail": str(issue.get("description") or "The vision review flagged this frame.")[:300]})
    return {"status": "partial" if partial else "flagged" if problems else "complete", "problems": problems,
            "claims": {outcome: counts.get(outcome, 0) for outcome in OUTCOMES}}


def summary(storyboard: MathStoryboard, beats: list[dict[str, Any]], lesson: dict[str, Any]) -> str:
    built = sum(entry.get("status") == "lowered" for entry in beats)
    counts = lesson["claims"]
    text = f"{storyboard.title}: {built} of {len(storyboard.beats)} beats built"
    if any(counts.values()):
        text += (f"; claims {counts['verified']} verified, {counts['disproved']} disproved, "
                 f"{counts['unsupported']} not checked, {counts['skipped']} skipped")
    if lesson["status"] != "complete":
        kinds = Counter(problem["kind"] for problem in lesson["problems"])
        parts = [f"{kinds['beat_dropped']} beat(s) not built" if kinds["beat_dropped"] else "",
                 f"{kinds['check_failed']} check(s) failed" if kinds["check_failed"] else "",
                 "no preview" if kinds["preview_missing"] else "",
                 f"{kinds['review_flagged']} review finding(s) open" if kinds["review_flagged"] else ""]
        prefix = "Partial lesson. " if lesson["status"] == "partial" else "Needs review. "
        text = prefix + text + "; " + ", ".join(part for part in parts if part)
    return text
