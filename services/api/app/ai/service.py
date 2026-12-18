"""Domain service for AI graph generation, targeted local repair, and proposal construction.

Decouples business orchestration from HTTP routers so both ``routers/ai.py`` and
``routers/pipeline.py`` depend on this service rather than on each other.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from uuid import uuid4

from ..api_support import animation_engine
from ..corrective import apply_repair_edits, plan_repair, repair_context, repair_diagnostics
from ..errors import ServiceUnavailableError, ValidationFailedError
from ..graph_patches import AIProposalRequest, GraphProposalReview, InvalidPatch, PatchApplication, apply_graph_patch, propose_patch
from ..proposal_runs import proposal_checkpoint
from ..registry import COMPONENT_BY_ID
from ..retrieval.knowledge import KnowledgeIndex, evidence_package, knowledge_index
from ..schemas import (
    GeneratedGraphAddition,
    GenerateGraphRequest,
    GraphEdge,
    GraphGenerationResponse,
    GraphNode,
    GraphRepairRequest,
    GraphRepairResponse,
    GraphRequest,
    NodeGraph,
    RepairEdits,
    TimelineEvent,
    ValidationIssue,
)
from ..telemetry import record, stage
from .schemas import GraphGenerationProvider, ProviderUnavailable


def rekey_colliding_nodes(addition: GeneratedGraphAddition, existing_ids: set[str]) -> GeneratedGraphAddition:
    """Give generated nodes that reuse an existing node ID a fresh ID.

    Models often reuse natural IDs such as ``circle`` when the scene already has
    one. Generation is append-only, so a reused ID names the new node: its edges
    and timeline events follow the rename and existing nodes stay untouched.
    """
    taken = existing_ids | {node.id for node in addition.nodes}
    renamed: dict[str, str] = {}
    for node in addition.nodes:
        if node.id not in existing_ids:
            continue
        suffix = 2
        while (candidate := f"{node.id[:76]}-{suffix}") in taken:
            suffix += 1
        renamed[node.id] = candidate
        taken.add(candidate)
    if not renamed:
        return addition
    return addition.model_copy(
        update={
            "nodes": [node.model_copy(update={"id": renamed.get(node.id, node.id)}) for node in addition.nodes],
            "edges": [
                edge.model_copy(
                    update={"source": renamed.get(edge.source, edge.source), "target": renamed.get(edge.target, edge.target)}
                )
                for edge in addition.edges
            ],
            "timeline": [
                event.model_copy(update={"node_id": renamed.get(event.node_id, event.node_id)})
                for event in addition.timeline
            ],
        }
    )


def request_local_repair(
    provider: GraphGenerationProvider,
    scene: GraphRequest,
    issues: list[ValidationIssue],
    prompt: str,
    *,
    protected: GraphRequest | None = None,
    evidence_limit: int = 24,
    index: KnowledgeIndex | None = None,
) -> tuple[GraphRequest, str, list[dict]]:
    active_index = index if index is not None else knowledge_index
    proposal_checkpoint("repairing")
    with stage("retrieval", operation="repair") as observation:
        plan = plan_repair(active_index, scene, issues, prompt, protected=protected, evidence_limit=evidence_limit)
        observation["candidates"] = len(plan.candidates)
    repair = getattr(provider, "repair", None)
    if not callable(repair):
        raise ProviderUnavailable("The configured LLM provider does not support targeted repairs.")
    graph, timeline = repair_context(scene, plan)
    scope = {**plan.scope(), "timelineEnd": max((event.start + event.duration for event in scene.timeline), default=0)}
    proposal_checkpoint("repairing")
    with stage("model_generation", operation="repair"):
        edits = repair(prompt, plan.candidates, graph, timeline, plan.issues, plan.evidence, scope)
    proposal_checkpoint("validating")
    if not isinstance(edits, RepairEdits):
        raise InvalidPatch("The provider did not return a valid repair edit list.")
    candidate = apply_repair_edits(scene, plan, edits)
    repaired_nodes = {node.id: node.component_id for node in candidate.graph.nodes}
    if any(repaired_nodes.get(node_id) not in choices for node_id, choices in plan.replacements.items()):
        raise InvalidPatch("The repair left a diagnosed unsupported component in the scene.", issues)
    compiled = animation_engine.compile(candidate.graph, candidate.timeline, candidate.scene)
    if not compiled.valid:
        raise InvalidPatch("The local repair still has compiler errors.", compiled.issues)
    return candidate, edits.summary, plan.evidence


def generate_graph_addition(
    request: GenerateGraphRequest,
    *,
    provider_factory: Callable[[], GraphGenerationProvider],
    index: KnowledgeIndex | None = None,
) -> GraphGenerationResponse:
    active_index = index if index is not None else knowledge_index
    existing_components = tuple(dict.fromkeys(node.component_id for node in request.graph.nodes))
    proposal_checkpoint("retrieving")
    with stage("retrieval", operation="generation") as observation:
        matched = active_index.generation_candidates(request.prompt, existing_components)
        observation["candidates"] = len(matched)
    if not matched:
        raise ValidationFailedError("The component registry found no relevant blocks for this request.")

    candidate_ids = {result["component"]["id"] for result in matched}
    candidate_defs = [{**result["component"], "dependencies": result["dependencies"]} for result in matched]
    # Reserve evidence slots for a single corrective attempt. Both stages fit in the saved proposal's provenance budget.
    retrieval_evidence = evidence_package(matched, limit=16)

    proposal_checkpoint("proposing")
    try:
        with stage("model_generation", operation="generation"):
            provider = provider_factory()
            proposal_checkpoint("proposing")
            addition = provider.generate(request.prompt, candidate_defs, request.graph, request.timeline, retrieval_evidence)
    except ProviderUnavailable as error:
        raise ServiceUnavailableError(str(error)) from error

    proposal_checkpoint("validating")
    record(
        "generation_draft",
        nodes=len(addition.nodes),
        unregistered_nodes=sum(node.component_id not in COMPONENT_BY_ID for node in addition.nodes),
        unretrieved_nodes=sum(node.component_id not in candidate_ids for node in addition.nodes),
    )
    existing_ids = {node.id for node in request.graph.nodes}
    if len({node.id for node in addition.nodes}) != len(addition.nodes):
        raise ValidationFailedError("The model returned duplicate node IDs. Request the proposal again.")
    addition = rekey_colliding_nodes(addition, existing_ids)
    generated_ids = {node.id for node in addition.nodes}

    new_nodes: list[GraphNode] = []
    issues: list[ValidationIssue] = []
    rightmost = max((node.position.x for node in request.graph.nodes), default=120)
    start_x = rightmost + 250
    for index_pos, generated in enumerate(addition.nodes):
        if generated.component_id not in candidate_ids:
            issues.append(
                ValidationIssue(
                    code="generation.component_not_retrieved",
                    nodeId=generated.id,
                    message=f"Generated component '{generated.component_id}' was not retrieved for this request.",
                )
            )
        parameters: dict[str, object] = {}
        for parameter in generated.parameters:
            if parameter.name in parameters:
                raise ValidationFailedError(f"Generated node '{generated.id}' repeats parameter '{parameter.name}'.")
            parameters[parameter.name] = parameter.value
        new_nodes.append(
            GraphNode.model_validate(
                {
                    "id": generated.id,
                    "componentId": generated.component_id,
                    "parameters": parameters,
                    "position": {"x": start_x + (index_pos % 2) * 235, "y": 90 + (index_pos // 2) * 150},
                }
            )
        )

    existing_end = max((event.start + event.duration for event in request.timeline), default=0)
    simultaneous_requested = any(
        term in request.prompt.casefold() for term in ("simultaneous", "at the same time", "in parallel", "concurrently")
    )
    existing_starts = {event.start for event in request.timeline}
    for event in addition.timeline:
        if event.node_id not in generated_ids:
            raise ValidationFailedError(f"Timeline event references generated node '{event.node_id}' which does not exist.")
        if event.start < existing_end and not (simultaneous_requested and event.start in existing_starts):
            raise ValidationFailedError(
                "Generated events must start after the existing timeline so current events remain unchanged."
            )

    all_node_ids = existing_ids | generated_ids
    for edge in addition.edges:
        if edge.source not in all_node_ids or edge.target not in all_node_ids:
            raise ValidationFailedError("Generated connections must reference existing or newly generated node IDs.")

    if (
        len(all_node_ids) > 300
        or len(request.graph.edges) + len(addition.edges) > 600
        or len(request.timeline) + len(addition.timeline) > 300
    ):
        raise ValidationFailedError("The generated addition exceeds the scene size limits.")

    graph = NodeGraph.model_validate(
        {
            "schemaVersion": request.graph.schema_version,
            "nodes": [node.model_dump(by_alias=True) for node in request.graph.nodes + new_nodes],
            "edges": [edge.model_dump(by_alias=True) for edge in request.graph.edges]
            + [
                GraphEdge.model_validate({**edge.model_dump(by_alias=True), "id": str(uuid4())}).model_dump(by_alias=True)
                for edge in addition.edges
            ],
        }
    )
    timeline = request.timeline + [
        TimelineEvent.model_validate(
            {
                "id": str(uuid4()),
                "nodeId": event.node_id,
                "start": event.start,
                "duration": event.duration,
                "easing": event.easing,
            }
        )
        for event in addition.timeline
    ]
    draft = GraphRequest(graph=graph, timeline=timeline, scene=request.scene)
    base = GraphRequest(graph=request.graph, timeline=request.timeline, scene=request.scene)
    if not issues:
        issues = animation_engine.compile(graph, timeline, request.scene).issues
    repair_evidence = []
    summary = addition.summary
    if issues:
        try:
            draft, summary, repair_evidence = request_local_repair(
                provider,
                draft,
                issues,
                request.prompt,
                protected=base,
                evidence_limit=8,
                index=active_index,
            )
            # Repairs must obey the same append-only generation timing rule.
            base_event_ids = {event.id for event in base.timeline}
            if any(
                event.id not in base_event_ids
                and event.start < existing_end
                and not (simultaneous_requested and event.start in existing_starts)
                for event in draft.timeline
            ):
                raise InvalidPatch("The repaired animation would change the existing timeline schedule.")
        except ProviderUnavailable as error:
            raise ValidationFailedError([issue.model_dump(by_alias=True) for issue in issues]) from error
        except InvalidPatch as error:
            diagnostics = list(dict.fromkeys(issue.model_dump_json(by_alias=True) for issue in [*issues, *error.issues]))
            raise ValidationFailedError([json.loads(item) for item in diagnostics]) from error
    evidence_ids = list(dict.fromkeys(item["recordId"] for item in [*retrieval_evidence, *repair_evidence]))
    return GraphGenerationResponse(
        graph=draft.graph,
        timeline=draft.timeline,
        summary=summary,
        retrievedComponents=matched,
        evidenceIds=evidence_ids,
        repairEvidence=repair_evidence,
    )


def repair_graph_scene(
    request: GraphRepairRequest,
    *,
    provider_factory: Callable[[], GraphGenerationProvider],
    index: KnowledgeIndex | None = None,
) -> GraphRepairResponse:
    prompt = request.prompt.strip() or "Repair the current graph while preserving its intended animation."
    proposal_checkpoint("validating")
    compiled = animation_engine.compile(request.graph, request.timeline, request.scene)
    issues = repair_diagnostics(compiled, request.issues)
    if not issues:
        raise ValidationFailedError("The current scene has no compiler or source-mapped runtime diagnostic to repair.")
    try:
        candidate, summary, evidence = request_local_repair(provider_factory(), request, issues, prompt, index=index)
    except ProviderUnavailable as error:
        raise ServiceUnavailableError(str(error)) from error
    except InvalidPatch as error:
        raise ValidationFailedError([issue.model_dump(by_alias=True) for issue in error.issues]) from error
    return GraphRepairResponse(
        graph=candidate.graph,
        timeline=candidate.timeline,
        summary=summary,
        evidenceIds=[item["recordId"] for item in evidence],
        evidence=evidence,
    )


def build_ai_proposal(
    request: AIProposalRequest,
    *,
    provider_factory: Callable[[], GraphGenerationProvider],
    index: KnowledgeIndex | None = None,
) -> GraphProposalReview:
    retrieved = []
    evidence_ids = []
    if request.mode == "generate":
        if len(request.prompt.strip()) < 5:
            raise ValidationFailedError("Describe the animation in at least five characters.")
        result = generate_graph_addition(
            GenerateGraphRequest(prompt=request.prompt, graph=request.graph, timeline=request.timeline, scene=request.scene),
            provider_factory=provider_factory,
            index=index,
        )
        retrieved = result.retrieved_components
        evidence_ids = result.evidence_ids
        repair_evidence = result.repair_evidence
    else:
        result = repair_graph_scene(
            GraphRepairRequest(
                prompt=request.prompt,
                graph=request.graph,
                timeline=request.timeline,
                scene=request.scene,
                issues=request.issues,
            ),
            provider_factory=provider_factory,
            index=index,
        )
        evidence_ids = result.evidence_ids
        repair_evidence = result.evidence
    candidate = GraphRequest(graph=result.graph, timeline=result.timeline, scene=request.scene)
    proposal_checkpoint("validating")
    try:
        with stage("patch_validation"):
            patch = propose_patch(
                request,
                candidate,
                reason=result.summary,
                project_id=request.project_id,
                scene_id=request.scene_id,
                evidence_ids=evidence_ids,
            )
            review = apply_graph_patch(
                PatchApplication(
                    graph=request.graph,
                    timeline=request.timeline,
                    scene=request.scene,
                    projectId=request.project_id,
                    sceneId=request.scene_id,
                    patch=patch,
                )
            )
    except InvalidPatch as error:
        raise ValidationFailedError([issue.model_dump(by_alias=True) for issue in error.issues]) from error
    except ValueError as error:
        raise ValidationFailedError(str(error)) from error
    return GraphProposalReview(
        graph=review.graph,
        timeline=review.timeline,
        scene=review.scene,
        ir_digest=review.ir_digest,
        mathFindings=review.math_findings,
        patch=patch,
        retrievedComponents=retrieved,
        repairEvidence=repair_evidence,
    )
