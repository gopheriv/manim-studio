from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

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


class SceneDocument(StrictModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(min_length=1, max_length=120)
    graph: NodeGraph = Field(default_factory=NodeGraph)
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    renderer_config: SceneConfig = Field(default_factory=SceneConfig, alias="rendererConfig")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), alias="createdAt")
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), alias="updatedAt")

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


class ProjectDocument(StrictModel):
    schema_version: Literal["1.0.0"] = Field(default="1.0.0", alias="schemaVersion")
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(default="Untitled Scene", min_length=1, max_length=120)
    graph: NodeGraph = Field(default_factory=NodeGraph)
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    scene: SceneConfig = Field(default_factory=SceneConfig)
    scenes: list[SceneDocument] = Field(default_factory=list, max_length=100)
    active_scene_id: str | None = Field(default=None, alias="activeSceneId")
    assets: list[ProjectAsset] = Field(default_factory=list, max_length=1000)
    source_version: str = Field(default="1.0.0", alias="sourceVersion", max_length=40)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), alias="createdAt")
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), alias="updatedAt")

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


class PreviewFrameRequest(GraphRequest):
    time: float = Field(default=0, ge=0, le=3600)


class ValidationIssue(StrictModel):
    code: str
    message: str
    node_id: str | None = Field(default=None, alias="nodeId")
    edge_id: str | None = Field(default=None, alias="edgeId")


class ValidationResult(StrictModel):
    valid: bool
    issues: list[ValidationIssue]


class CompileResult(StrictModel):
    valid: bool
    code: str | None = None
    issues: list[ValidationIssue]


class RenderRequest(StrictModel):
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId", max_length=160)
    revision: str | None = Field(default=None, max_length=128)
    scene_name: str | None = Field(default=None, alias="sceneName", max_length=160)
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(default_factory=list)
    scene: SceneConfig = Field(default_factory=SceneConfig)


class RenderJobResponse(StrictModel):
    id: str
    status: Literal["queued", "running", "succeeded", "failed", "cancelled"]
    created_at: datetime = Field(alias="createdAt")
    updated_at: datetime = Field(alias="updatedAt")
    project_id: str | None = Field(default=None, alias="projectId")
    scene_id: str | None = Field(default=None, alias="sceneId")
    revision: str | None = None
    scene_name: str | None = Field(default=None, alias="sceneName")
    message: str | None = None
    artifact_url: str | None = Field(default=None, alias="artifactUrl")
    logs_url: str | None = Field(default=None, alias="logsUrl")


class SearchRequest(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    limit: int = Field(default=8, ge=1, le=30)
    category: str | None = Field(default=None, max_length=80)
    tags: list[str] = Field(default_factory=list, max_length=20)
    manim_version: str | None = Field(default=None, alias="manimVersion", max_length=40)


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


class GraphRepairRequest(StrictModel):
    prompt: str = Field(default="", max_length=1200)
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(default_factory=list, max_length=300)
    issues: list[str] = Field(min_length=1, max_length=60)


class GraphRepairResponse(StrictModel):
    graph: NodeGraph
    timeline: list[TimelineEvent] = Field(max_length=300)
    summary: str = Field(min_length=1, max_length=500)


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


class ComponentSearchResult(StrictModel):
    score: float
    component: dict[str, Any]
    matched_terms: list[str] = Field(alias="matchedTerms")
    evidence: list[RetrievalEvidence] = Field(default_factory=list)
    retrieval_mode: Literal["bm25", "hybrid"] = Field(default="bm25", alias="retrievalMode")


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

