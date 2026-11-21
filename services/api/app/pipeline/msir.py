"""MSIR: the typed Mathematical Storyboard IR (``m2m.msir.v1``).

A storyboard is the model's plan for an animation in mathematical terms: beats with objects, actions, timing and
claims to verify. It never contains Python. Each beat is lowered into registered blocks by the existing graph
generator, so the compiler remains the only producer of Manim CE source.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, FiniteFloat

from ..registry import COMPONENT_BY_ID
from ..schemas import StrictModel

MSIR_VERSION = "m2m.msir.v1"
ObjectRole = Literal["axes", "curve", "formula", "label", "shape", "vector", "point", "area", "graph", "table", "tracker", "other"]
Region = Literal["center", "left", "right", "top", "bottom", "top_left", "top_right", "bottom_left", "bottom_right"]
Verb = Literal["introduce", "transform", "highlight", "move", "trace", "remove", "wait"]
ClaimKind = Literal["derivative", "integral", "limit", "equation", "identity", "matrix", "point", "physics", "other"]
_ID = r"^[a-z][a-z0-9_]{0,39}$"
_CLAIM_ID = r"^[a-z][a-z0-9_]{0,47}$"


def check_node_id(claim_id: str) -> str:
    """The node ID a beat is asked to give the verification block that tests a claim."""
    return f"check_{claim_id}"


class MSIRObject(StrictModel):
    id: str = Field(pattern=_ID)
    role: ObjectRole
    description: str = Field(min_length=1, max_length=240)
    component_hint: str | None = Field(default=None, alias="componentHint", max_length=100)
    region: Region = "center"


class MSIRAction(StrictModel):
    verb: Verb
    targets: list[str] = Field(default_factory=list, max_length=6)
    description: str = Field(min_length=1, max_length=240)


CheckOperation = Literal["equivalent", "derivative", "derivative_at", "antiderivative", "definite_integral", "limit"]
LimitDirection = Literal["both", "left", "right"]


class ClaimCheck(StrictModel):
    """A claim stated as one Verify Expression check in x; the pipeline adds it as block ``check_<claim id>``."""
    operation: CheckOperation
    expression: str = Field(min_length=1, max_length=120)
    expected: str = Field(min_length=1, max_length=120)
    point: FiniteFloat | None = None
    direction: LimitDirection | None = None
    interval: tuple[FiniteFloat, FiniteFloat] | None = None
    subject_id: str | None = Field(default=None, alias="subjectId", pattern=_ID)

    def incomplete_reason(self) -> str | None:
        if self.operation in {"limit", "derivative_at"} and self.point is None:
            return "The check requires a finite x coordinate."
        if self.operation == "definite_integral" and (self.interval is None or self.interval[0] >= self.interval[1]):
            return "The check requires increasing integration bounds."
        return None

    def summary(self) -> str:
        if self.incomplete_reason():
            return f"Incomplete {self.operation} check"
        if self.operation == "derivative":
            return f"d/dx({self.expression}) = {self.expected}"
        if self.operation == "derivative_at":
            return f"d/dx({self.expression}) at x = {_number(self.point)} is {self.expected}"
        if self.operation == "antiderivative":
            return f"an antiderivative of {self.expression} is {self.expected}"
        if self.operation == "definite_integral":
            left, right = self.interval
            return f"integral of {self.expression} from {_number(left)} to {_number(right)} = {self.expected}"
        if self.operation == "limit":
            side = {"left": "⁻", "right": "⁺"}.get(self.direction or "both", "")
            return f"lim x→{_number(self.point)}{side} {self.expression} = {self.expected}"
        return f"{self.expression} = {self.expected}"


def _number(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


class MSIRClaim(StrictModel):
    # Assigned by ``MathStoryboard.normalized`` (the model does not choose it): "<beat id>_c<n>", stable for the run.
    id: str | None = Field(default=None, pattern=_CLAIM_ID)
    kind: ClaimKind
    statement: str = Field(min_length=1, max_length=240)
    check: ClaimCheck | None = None
    required: bool = True
    object_ids: list[str] = Field(default_factory=list, alias="objectIds", max_length=4)


class StoryboardBeat(StrictModel):
    id: str = Field(pattern=_ID)
    title: str = Field(min_length=1, max_length=100)
    narration: str = Field(min_length=1, max_length=400)
    duration_seconds: float = Field(alias="durationSeconds", ge=0.5, le=20)
    objects: list[MSIRObject] = Field(min_length=1, max_length=8)
    actions: list[MSIRAction] = Field(min_length=1, max_length=8)
    claims: list[MSIRClaim] = Field(default_factory=list, max_length=4)


class MathStoryboard(StrictModel):
    schema_version: Literal["m2m.msir.v1"] = Field(default=MSIR_VERSION, alias="schemaVersion")
    title: str = Field(min_length=1, max_length=120)
    learning_goal: str = Field(alias="learningGoal", min_length=1, max_length=400)
    audience: str = Field(min_length=1, max_length=120)
    beats: list[StoryboardBeat] = Field(min_length=1, max_length=6)

    def normalized(self) -> MathStoryboard:
        """Drop unregistered component hints, make beat ids unique and give every claim a stable id."""
        seen: set[str] = set()
        beats = []
        for index, beat in enumerate(self.beats):
            beat_id = beat.id if beat.id not in seen else f"{beat.id}_{index + 1}"
            seen.add(beat_id)
            objects = [obj.model_copy(update={"component_hint": obj.component_hint if obj.component_hint in COMPONENT_BY_ID else None})
                       for obj in beat.objects]
            claims = [claim.model_copy(update={"id": f"{beat_id}_c{number}"}) for number, claim in enumerate(beat.claims, 1)]
            beats.append(beat.model_copy(update={"id": beat_id, "objects": objects, "claims": claims}))
        return self.model_copy(update={"beats": beats})


def _string(max_length: int, *, nullable: bool = False, pattern: str | None = None, enum: tuple[str, ...] | None = None) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": ["string", "null"] if nullable else "string"}
    if enum is not None:
        schema["enum"] = [*enum, None] if nullable else list(enum)
    else:
        schema.update(minLength=1, maxLength=max_length)
        if pattern:
            schema["pattern"] = pattern
    return schema


def _object(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(properties)}


def storyboard_schema(component_ids: list[str]) -> dict[str, Any]:
    """Strict JSON Schema for structured output (every property required; optional values are nullable)."""
    role, region, verb, kind = (ObjectRole.__args__, Region.__args__, Verb.__args__, ClaimKind.__args__)
    obj = _object({
        "id": _string(40, pattern=_ID),
        "role": _string(0, enum=role),
        "description": _string(240),
        "componentHint": _string(0, nullable=True, enum=tuple(component_ids)) if component_ids else _string(100, nullable=True),
        "region": _string(0, enum=region),
    })
    action = _object({"verb": _string(0, enum=verb), "targets": {"type": "array", "maxItems": 6, "items": _string(40)},
                      "description": _string(240)})
    check = _object({
        "operation": _string(0, enum=CheckOperation.__args__),
        "expression": _string(120),
        "expected": _string(120),
        "point": {"type": ["number", "null"]},
        "direction": _string(0, nullable=True, enum=LimitDirection.__args__),
        "interval": {"anyOf": [{"type": "array", "minItems": 2, "maxItems": 2, "items": {"type": "number"}}, {"type": "null"}]},
        "subjectId": _string(40, nullable=True, pattern=_ID),
    })
    claim = _object({"kind": _string(0, enum=kind), "statement": _string(240), "check": {"anyOf": [check, {"type": "null"}]},
                     "required": {"type": "boolean"},
                     "objectIds": {"type": "array", "maxItems": 4, "items": _string(40, pattern=_ID)}})
    beat = _object({
        "id": _string(40, pattern=_ID),
        "title": _string(100),
        "narration": _string(400),
        "durationSeconds": {"type": "number", "minimum": 0.5, "maximum": 20},
        "objects": {"type": "array", "minItems": 1, "maxItems": 8, "items": obj},
        "actions": {"type": "array", "minItems": 1, "maxItems": 8, "items": action},
        "claims": {"type": "array", "maxItems": 4, "items": claim},
    })
    return _object({
        "schemaVersion": _string(0, enum=(MSIR_VERSION,)),
        "title": _string(120),
        "learningGoal": _string(400),
        "audience": _string(120),
        "beats": {"type": "array", "minItems": 1, "maxItems": 6, "items": beat},
    })


def _later_checked_claims(storyboard: MathStoryboard, index: int) -> list[MSIRClaim]:
    return [claim for later in storyboard.beats[index + 1:] for claim in later.claims
            if claim.required and claim.check and not claim.check.incomplete_reason()]


def later_subject_claims(storyboard: MathStoryboard, index: int) -> list[MSIRClaim]:
    """Find required later checks whose subject is planned in this beat."""
    object_ids = {obj.id for obj in storyboard.beats[index].objects}
    return [claim for claim in _later_checked_claims(storyboard, index) if claim.check.subject_id in object_ids]


def later_presentation_objects(storyboard: MathStoryboard, index: int) -> tuple[str, ...]:
    needed = {node_id for claim in _later_checked_claims(storyboard, index) for node_id in claim.object_ids}
    return tuple(obj.id for obj in storyboard.beats[index].objects if obj.id in needed)


def beat_prompt(storyboard: MathStoryboard, index: int, limit: int = 1200) -> str:
    """Compact natural-language request for one beat, within the graph generator's prompt limit."""
    beat = storyboard.beats[index]
    lines = [f"Beat {index + 1}/{len(storyboard.beats)} of '{storyboard.title}': {beat.title}. Run about {beat.duration_seconds:g}s.",
             "Use the exact planned object IDs as graph node IDs. Add an animation.wait node and schedule its ID "
             "to hold the final pose for at least 0.6s. The pipeline supplies claim check blocks."]
    for claim in beat.claims:
        if claim.check and claim.check.subject_id:
            lines.append(f"Show claim on node {claim.check.subject_id}: {claim.check.summary()}")
        if claim.object_ids:
            lines.append(f"Also show these nodes for that claim: {', '.join(claim.object_ids)}.")
    for claim in later_subject_claims(storyboard, index):
        lines.append(f"Build {claim.check.subject_id} using the exact math for this later claim: {claim.check.summary()}")
        if claim.check.operation == "limit":
            lines.append(f"Use geometry.function_graph for {claim.check.subject_id}. Set discontinuities at undefined x-values.")
    if needed := later_presentation_objects(storyboard, index):
        lines.append(f"Build these exact object IDs now for later required claims: {', '.join(needed)}.")
    lines.append("Reuse objects from earlier beats by their existing node IDs instead of drawing them again.")
    lines += [f"- {obj.id} ({obj.role}, {obj.region.replace('_', ' ')}): {obj.description}"
              + (f" [use {obj.component_hint}]" if obj.component_hint else "") for obj in beat.objects]
    lines += [f"* {action.verb} {', '.join(action.targets)}: {action.description}" for action in beat.actions]
    lines.append(f"Narration: {beat.narration}")
    text = "\n".join(lines)
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"
