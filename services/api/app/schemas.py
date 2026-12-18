from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Position(StrictModel):
    x: float = 0
    y: float = 0


class GraphNode(StrictModel):
    id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    component_id: str = Field(alias="componentId", min_length=1, max_length=100)
    parameters: dict[str, Any] = Field(default_factory=dict)
    position: Position = Field(default_factory=Position)


class GraphEdge(StrictModel):
    id: str = Field(min_length=1, max_length=160)
    source: str
    target: str
    source_handle: str = Field(alias="sourceHandle", default="object")
    target_handle: str = Field(alias="targetHandle", default="object")


class NodeGraph(StrictModel):
    schema_version: Literal["1.0.0"] = Field(default="1.0.0", alias="schemaVersion")
    nodes: list[GraphNode] = Field(default_factory=list, max_length=300)
    edges: list[GraphEdge] = Field(default_factory=list, max_length=600)


class TimelineEvent(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    node_id: str = Field(alias="nodeId")
    start: float = Field(ge=0, le=3600)
    duration: float = Field(gt=0, le=600)
    easing: Literal["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"] = "linear"


class SceneConfig(StrictModel):
    background: str = Field(default="#101722", pattern=r"^#[0-9a-fA-F]{6}$")
    quality: Literal["preview", "production"] = "preview"
    frame_rate: int = Field(default=30, alias="frameRate", ge=1, le=60)
    frame_width: float = Field(default=14.222, alias="frameWidth", gt=1, le=30)
    frame_height: float = Field(default=8, alias="frameHeight", gt=1, le=20)
    pixel_width: int | None = Field(default=None, alias="pixelWidth", ge=256, le=3840)
    pixel_height: int | None = Field(default=None, alias="pixelHeight", ge=144, le=2160)

    @model_validator(mode="after")
    def resolution_dimensions_are_paired(self) -> SceneConfig:
        if (self.pixel_width is None) != (self.pixel_height is None):
            raise ValueError("Pixel width and height must be configured together.")
        return self


def preset_pixel_dimensions(quality: str) -> tuple[int, int]:
    return (854, 480) if quality == "preview" else (1920, 1080)


class AudioClip(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()), min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=120)
    kind: Literal["voiceover", "music", "sfx"] = "voiceover"
    asset_id: str = Field(alias="assetId", min_length=1, max_length=80)
    start: float = Field(default=0.0, ge=0.0, le=3600.0)
    trim_start: float = Field(default=0.0, alias="trimStart", ge=0.0, le=3600.0)
    duration: float | None = Field(default=None, gt=0.0, le=3600.0)
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    fade_in: float = Field(default=0.0, alias="fadeIn", ge=0.0, le=60.0)
    fade_out: float = Field(default=0.0, alias="fadeOut", ge=0.0, le=60.0)
    muted: bool = False
    caption_text: str | None = Field(default=None, alias="captionText", max_length=2000)

    @field_validator("label")
    @classmethod
    def clip_label_not_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Audio clip label cannot be blank")
        return normalized


class SceneDocument(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(min_length=1, max_length=120)
    graph: NodeGraph = Field(default_factory=NodeGraph)
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    audio_tracks: list[AudioClip] = Field(default_factory=list, alias="audioTracks", max_length=64)
    renderer_config: SceneConfig = Field(default_factory=SceneConfig, alias="rendererConfig")
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="createdAt")
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="updatedAt")

    @field_validator("name")
    @classmethod
    def scene_name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Scene name cannot be blank")
        return value.strip()


class CreateSceneRequest(StrictModel):
    name: str = Field(min_length=1, max_length=120)

    @field_validator("name")
    @classmethod
    def create_scene_name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Scene name cannot be blank")
        return value.strip()


class ProjectAsset(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(min_length=1, max_length=160)
    media_type: str = Field(alias="mediaType", min_length=1, max_length=120)
    location: str = Field(min_length=1, max_length=2048)
    size_bytes: int | None = Field(default=None, alias="sizeBytes", ge=0)


class SavedComponentCreate(StrictModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=500)
    tags: list[str] = Field(default_factory=list, max_length=20)
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)

    @field_validator("name", "description")
    @classmethod
    def saved_component_text_not_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Saved component text cannot be blank")
        return normalized

    @field_validator("tags")
    @classmethod
    def saved_component_tags_are_normalized(cls, value: list[str]) -> list[str]:
        normalized = [tag.strip() for tag in value]
        if any(not tag or len(tag) > 40 for tag in normalized):
            raise ValueError("Tags must contain 1 to 40 non-whitespace characters")
        if len({tag.casefold() for tag in normalized}) != len(normalized):
            raise ValueError("Tags must be unique")
        return normalized

    @model_validator(mode="after")
    def saved_graph_must_contain_nodes(self) -> SavedComponentCreate:
        if not self.graph.nodes:
            raise ValueError("A saved component must contain at least one graph node")
        return self


class SavedComponentSummary(StrictModel):
    id: str
    schema_version: Literal["1.0.0"] = Field(alias="schemaVersion")
    name: str
    description: str
    tags: list[str]
    component_ids: list[str] = Field(alias="componentIds")
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")


class SavedComponentDocument(SavedComponentSummary):
    graph: NodeGraph
    timeline: list[TimelineEvent]


class ProjectSummary(StrictModel):
    id: str
    name: str
    updated_at: datetime = Field(alias="updatedAt")
    scene_count: int = Field(alias="sceneCount", ge=1)


class ProjectDocument(StrictModel):
    schema_version: Literal["1.0.0"] = Field(default="1.0.0", alias="schemaVersion")
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(default="Untitled Scene", min_length=1, max_length=120)
    graph: NodeGraph = Field(default_factory=NodeGraph)
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    audio_tracks: list[AudioClip] = Field(default_factory=list, alias="audioTracks", max_length=64)
    scene: SceneConfig = Field(default_factory=SceneConfig)
    scenes: list[SceneDocument] = Field(default_factory=list, max_length=100)
    active_scene_id: str | None = Field(default=None, alias="activeSceneId")
    assets: list[ProjectAsset] = Field(default_factory=list, max_length=1000)
    source_version: str = Field(default="1.0.0", alias="sourceVersion", max_length=40)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="createdAt")
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC), alias="updatedAt")

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Project name cannot be blank")
        return value.strip()


class GraphRequest(StrictModel):
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(default_factory=list)
    scene: SceneConfig = Field(default_factory=SceneConfig)


class SceneCompileRequest(GraphRequest):
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)


class PreviewFrameRequest(GraphRequest):
    time: float = Field(default=0, ge=0, le=3600)
    project_id: str | None = Field(default=None, alias="projectId", max_length=160)
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)
    renderer_backend: Literal["cairo", "opengl"] | None = Field(default=None, alias="rendererBackend")


class ValidationIssue(StrictModel):
    code: str
    message: str
    node_id: str | None = Field(default=None, alias="nodeId")
    edge_id: str | None = Field(default=None, alias="edgeId")
    port_id: str | None = Field(default=None, alias="portId")
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId")
    event_id: str | None = Field(default=None, alias="eventId")
    related_event_id: str | None = Field(default=None, alias="relatedEventId")
    target_id: str | None = Field(default=None, alias="targetId")
    property: str | None = None
    start: float | None = None
    end: float | None = None
    resolution: str | None = None
    source_line: int | None = Field(default=None, alias="sourceLine")
    operation: str | None = None
    parameters: tuple[str, ...] = ()


class SymbolicClaim(StrictModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    operation: Literal["equivalent", "derivative", "derivative_at", "antiderivative", "definite_integral", "limit"]
    expression: str = Field(min_length=1, max_length=120)
    expected: str = Field(min_length=1, max_length=120)
    domain: Literal["real", "integer", "complex"] = "real"
    assumption: Literal["none", "positive", "nonnegative", "nonzero"] = "none"
    interval: tuple[float, float] | None = None
    point: float = 0
    direction: Literal["both", "left", "right"] = "both"


class TangentClaim(StrictModel):
    kind: Literal["tangent"] = "tangent"
    expression: str = Field(min_length=1, max_length=120)
    at_x: float = Field(ge=-10, le=10)
    start: tuple[float, float]
    end: tuple[float, float]
    axes_bounds: tuple[float, float, float, float]
    axes_lengths: tuple[float, float]
    # Set for a Tangent at x block: the line is built through (x0, f(x0)) with slope f'(x0) on the same graph.
    line_at_x: float | None = Field(default=None, ge=-20, le=20)


class MathFinding(StrictModel):
    status: Literal["verified", "disproved", "unknown", "unsupported", "error"]
    property: str
    expression: str
    expected: str
    method: Literal["symbolic", "exact_counterexample", "exact_arithmetic", "domain_analysis", "verification",
                    "numerical_tolerance"]
    assumptions: list[str]
    message: str
    counterexample: str | None = None
    node_id: str | None = Field(default=None, alias="nodeId")
    source_node_id: str | None = Field(default=None, alias="sourceNodeId")
    override: bool = False


class ValidationResult(StrictModel):
    valid: bool
    issues: list[ValidationIssue]
    math_findings: list[MathFinding] = Field(default_factory=list, alias="mathFindings")


class SourceMapEntry(StrictModel):
    start_line: int = Field(alias="startLine", ge=1)
    end_line: int = Field(alias="endLine", ge=1)
    node_id: str = Field(alias="nodeId")
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId")
    event_id: str | None = Field(default=None, alias="eventId")
    operation: str
    parameters: tuple[str, ...] = ()


class CompileResult(StrictModel):
    valid: bool
    code: str | None = None
    issues: list[ValidationIssue]
    source_map: list[SourceMapEntry] = Field(default_factory=list, alias="sourceMap")
    math_findings: list[MathFinding] = Field(default_factory=list, alias="mathFindings")
    ir_digest: str | None = Field(default=None, alias="irDigest")
    compiler_version: str | None = Field(default=None, alias="compilerVersion")
    render_profile: SceneConfig | None = Field(default=None, alias="renderProfile")


class RenderRequest(StrictModel):
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)
    revision: str | None = Field(default=None, max_length=128)
    scene_name: str | None = Field(default=None, alias="sceneName", max_length=160)
    approved_run_id: UUID | None = Field(default=None, alias="approvedRunId")
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(default_factory=list)
    scene: SceneConfig = Field(default_factory=SceneConfig)
    audio_tracks: list[AudioClip] = Field(default_factory=list, alias="audioTracks", max_length=64)
    renderer_backend: Literal["cairo", "opengl"] | None = Field(default=None, alias="rendererBackend")


ActiveRenderStage = Literal["preparing", "running", "encoding", "verifying"]
RenderStage = Literal[ActiveRenderStage, "queued", "completed", "failed", "cancelled"]


class RenderJobResponse(StrictModel):
    id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    stage: RenderStage
    attempt: int | None = Field(default=None, ge=1)
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId")
    revision: str | None = None
    scene_name: str | None = Field(default=None, alias="sceneName")
    message: str | None = None
    artifact_url: str | None = Field(default=None, alias="artifactUrl")
    logs_url: str | None = Field(default=None, alias="logsUrl")
    diagnostics: list[ValidationIssue] = Field(default_factory=list)
    manifest_url: str | None = Field(default=None, alias="manifestUrl")
    visual_status: Literal["complete", "findings", "partial", "not_run"] | None = Field(default=None, alias="visualStatus")
    visual_finding_count: int = Field(default=0, alias="visualFindingCount", ge=0)
    budget_seconds: int | None = Field(default=None, alias="budgetSeconds", ge=1)
    budget_deadline: datetime | None = Field(default=None, alias="budgetDeadline")
    has_audio: bool = Field(default=False, alias="hasAudio")
    subtitles_url: str | None = Field(default=None, alias="subtitlesUrl")


class RendererConfigUpdateRequest(StrictModel):
    queue_mode: Literal["local", "remote"] = Field(alias="queueMode")
    default_backend: Literal["cairo", "opengl"] = Field(default="cairo", alias="defaultBackend")
    url: str | None = Field(default=None, max_length=300)
    name: str | None = Field(default=None, max_length=60)
    token: str | None = Field(default=None, max_length=512)
    token_file: str | None = Field(default=None, alias="tokenFile", max_length=512)


class RendererConnectionTestRequest(StrictModel):
    url: str = Field(min_length=1, max_length=300)
    name: str | None = Field(default=None, max_length=60)
    token: str | None = Field(default=None, max_length=512)
    token_file: str | None = Field(default=None, alias="tokenFile", max_length=512)


class AudioProbeResponse(StrictModel):
    duration: float
    sample_rate: int | None = Field(default=None, alias="sampleRate")
    channels: int | None = None
    codec: str | None = None
    peaks: list[float] = Field(default_factory=list)


class TtsSynthesizeRequest(StrictModel):
    text: str = Field(min_length=1, max_length=2000)
    label: str | None = Field(default=None, max_length=120)
    start: float = Field(default=0.0, ge=0.0, le=3600.0)
    provider: Literal["auto", "openai", "local"] = "auto"
    voice: str | None = Field(default=None, max_length=120)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    volume: float = Field(default=1.0, ge=0.0, le=2.0)
    kind: Literal["voiceover", "music", "sfx"] = "voiceover"

    @field_validator("text")
    @classmethod
    def tts_text_not_blank(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Voiceover script text cannot be blank")
        return normalized


class TtsSynthesizeResponse(StrictModel):
    asset: ProjectAsset
    probe: AudioProbeResponse
    clip: AudioClip
    provider: str


class StoredRender(StrictModel):
    id: str
    project_id: str | None = Field(default=None, alias="projectId")
    project_name: str | None = Field(default=None, alias="projectName")
    scene_name: str | None = Field(default=None, alias="sceneName")
    quality: str
    created_at: datetime = Field(alias="createdAt")
    size_bytes: int = Field(alias="sizeBytes", ge=0)
    artifact_url: str = Field(alias="artifactUrl")


class AccountStorage(StrictModel):
    used_bytes: int = Field(alias="usedBytes", ge=0)
    asset_bytes: int = Field(alias="assetBytes", ge=0)
    render_bytes: int = Field(alias="renderBytes", ge=0)
    limit_bytes: int | None = Field(default=None, alias="limitBytes", ge=1)
    renders: list[StoredRender] = Field(default_factory=list)


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=30)
    category: str | None = Field(default=None, max_length=80)
    tags: list[str] = Field(default_factory=list, max_length=20)
    manim_version: str | None = Field(default=None, alias="manimVersion", max_length=40)
    include_dependencies: bool = Field(default=False, alias="includeDependencies")


class SuggestAnimationRequest(StrictModel):
    prompt: str = Field(min_length=2, max_length=500)
    limit: int = Field(default=6, ge=1, le=20)
    manim_version: str | None = Field(default=None, alias="manimVersion", max_length=40)


class ExplainNodeRequest(StrictModel):
    component_id: str = Field(alias="componentId", min_length=1, max_length=100)
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=30)
    question: str = Field(default="", max_length=500)


class GenerateGraphRequest(StrictModel):
    prompt: str = Field(min_length=5, max_length=1200)
    graph: NodeGraph = Field(default_factory=NodeGraph)
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    audio_tracks: list[AudioClip] = Field(default_factory=list, alias="audioTracks", max_length=64)
    scene: SceneConfig = Field(default_factory=SceneConfig)


class GraphRepairRequest(GraphRequest):
    prompt: str = Field(default="", max_length=1200)
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    issues: list[str | ValidationIssue] = Field(default_factory=list, max_length=60)


class GraphRepairResponse(StrictModel):
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(max_length=300)
    summary: str = Field(min_length=1, max_length=500)
    evidence_ids: list[str] = Field(default_factory=list, alias="evidenceIds", max_length=24)
    evidence: list[RetrievalEvidence] = Field(default_factory=list, max_length=24)


class GeneratedParameter(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    value: Any


class GeneratedNode(StrictModel):
    id: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_-]+$")
    component_id: str = Field(alias="componentId", min_length=1, max_length=100)
    parameters: list[GeneratedParameter] = Field(default_factory=list, max_length=30)


class GeneratedEdge(StrictModel):
    source: str
    target: str
    source_handle: str = Field(alias="sourceHandle")
    target_handle: str = Field(alias="targetHandle")


class GeneratedTimelineEvent(StrictModel):
    node_id: str = Field(alias="nodeId")
    start: float = Field(ge=0, le=3600)
    duration: float = Field(gt=0, le=600)
    easing: Literal["linear", "smooth", "ease_in_sine", "ease_out_sine", "ease_in_out_sine"] = "linear"


class GeneratedGraphAddition(StrictModel):
    nodes: list[GeneratedNode] = Field(min_length=1, max_length=30)
    edges: list[GeneratedEdge] = Field(max_length=60)
    timeline: list[GeneratedTimelineEvent] = Field(min_length=1, max_length=60)
    summary: str = Field(min_length=1, max_length=500)


MAX_REPAIR_EDITS = 12


class RepairNodeEdit(StrictModel):
    node_id: str = Field(alias="nodeId")
    component_id: str | None = Field(default=None, alias="componentId", max_length=100)
    parameters: list[GeneratedParameter] = Field(default_factory=list, max_length=12)
    remove_parameters: list[str] = Field(default_factory=list, alias="removeParameters", max_length=12)


class RepairConnection(GeneratedEdge):
    edge_id: str | None = Field(default=None, alias="edgeId")


class RepairEvent(GeneratedTimelineEvent):
    event_id: str | None = Field(default=None, alias="eventId")


class RepairEdits(StrictModel):
    nodes: list[RepairNodeEdit] = Field(default_factory=list, max_length=MAX_REPAIR_EDITS)
    add_nodes: list[GeneratedNode] = Field(default_factory=list, alias="addNodes", max_length=MAX_REPAIR_EDITS)
    connections: list[RepairConnection] = Field(default_factory=list, max_length=MAX_REPAIR_EDITS)
    disconnect: list[str] = Field(default_factory=list, max_length=MAX_REPAIR_EDITS)
    events: list[RepairEvent] = Field(default_factory=list, max_length=MAX_REPAIR_EDITS)
    remove_events: list[str] = Field(default_factory=list, alias="removeEvents", max_length=MAX_REPAIR_EDITS)
    summary: str = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def check_edit_budget(self) -> RepairEdits:
        edits = sum(map(len, (self.nodes, self.add_nodes, self.connections, self.disconnect, self.events, self.remove_events)))
        if not 1 <= edits <= MAX_REPAIR_EDITS:
            raise ValueError(f"A repair requires between 1 and {MAX_REPAIR_EDITS} edits.")
        return self


class RetrievalEvidence(StrictModel):
    record_id: str = Field(alias="recordId")
    kind: str
    title: str
    source_title: str = Field(alias="sourceTitle")
    source_url: str = Field(alias="sourceUrl")
    source_version: str = Field(alias="sourceVersion")
    retrieved_at: str | None = Field(default=None, alias="retrievedAt")
    supported_manim_versions: list[str] = Field(default_factory=list, alias="supportedManimVersions")
    score: float
    excerpt: str


class CompatibleOutput(StrictModel):
    component_id: str = Field(alias="componentId")
    port_id: str = Field(alias="portId")


class InputDependency(StrictModel):
    port_id: str = Field(alias="portId")
    data_type: str = Field(alias="dataType")
    required: bool
    multiple: bool
    required_capabilities: list[str] = Field(alias="requiredCapabilities")
    providers: list[CompatibleOutput]


class ComponentSearchResult(StrictModel):
    score: float
    component: dict[str, Any]
    matched_terms: list[str] = Field(alias="matchedTerms")
    evidence: list[RetrievalEvidence] = Field(default_factory=list)
    retrieval_mode: Literal["bm25", "hybrid"] = Field(default="bm25", alias="retrievalMode")
    match_kind: Literal["ranked", "exact", "dependency", "companion"] = Field(default="ranked", alias="matchKind")
    dependencies: list[InputDependency] = Field(default_factory=list)


class AnimationSuggestionResponse(StrictModel):
    suggestions: list[ComponentSearchResult]


class NodeParameterNote(StrictModel):
    parameter: str = Field(min_length=1, max_length=80)
    note: str = Field(min_length=1, max_length=400)


class NodeExplanationContent(StrictModel):
    explanation: str = Field(min_length=1, max_length=900)
    parameter_notes: list[NodeParameterNote] = Field(default_factory=list, alias="parameterNotes", max_length=30)
    caveats: list[str] = Field(default_factory=list, max_length=8)


class NodeExplanationResponse(NodeExplanationContent):
    component_id: str = Field(alias="componentId")
    evidence: list[RetrievalEvidence] = Field(default_factory=list)


class ReindexRequest(StrictModel):
    include_upstream: bool = Field(default=False, alias="includeUpstream")
    max_pages: int = Field(default=800, alias="maxPages", ge=1, le=2000)


class KnowledgeIndexStatus(StrictModel):
    records: int
    components: int
    sources: int
    semantic_enabled: bool = Field(default=False, alias="semanticEnabled")
    vectors_indexed: int = Field(default=0, alias="vectorsIndexed")
    upstream_version: str | None = Field(default=None, alias="upstreamVersion")
    upstream_pages_discovered: int = Field(default=0, alias="upstreamPagesDiscovered")
    upstream_pages_fetched: int = Field(default=0, alias="upstreamPagesFetched")
    upstream_pages_failed: int = Field(default=0, alias="upstreamPagesFailed")
    upstream_pages_skipped: int = Field(default=0, alias="upstreamPagesSkipped")


class GraphGenerationResponse(StrictModel):
    graph: NodeGraph
    timeline: list[TimelineEvent]
    summary: str
    retrieved_components: list[ComponentSearchResult] = Field(alias="retrievedComponents")
    evidence_ids: list[str] = Field(default_factory=list, alias="evidenceIds", max_length=24)
    repair_evidence: list[RetrievalEvidence] = Field(default_factory=list, alias="repairEvidence", max_length=8)

