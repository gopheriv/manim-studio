"""Persisted evidence from a bounded visual assessment of an exported video."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from ..schemas import StrictModel

VisualStatus = Literal["complete", "findings", "partial", "not_run"]
FrameSide = Literal["left", "right", "top", "bottom"]


class FrameSample(StrictModel):
    requested_time: float = Field(alias="requestedTime", ge=0)
    time: float = Field(ge=0)
    reasons: list[str]
    foreground_fraction: float = Field(alias="foregroundFraction", ge=0, le=1)
    edges: list[FrameSide]
    native_label_count: int | None = Field(default=None, alias="nativeLabelCount", ge=0)
    native_label_ids: list[str] = Field(default_factory=list, alias="nativeLabelIds", max_length=64)
    label_size_ids: list[str] = Field(default_factory=list, alias="labelSizeIds", max_length=64)
    label_contrast_ids: list[str] = Field(default_factory=list, alias="labelContrastIds", max_length=64)
    layout_object_ids: list[str] = Field(default_factory=list, alias="layoutObjectIds", max_length=32)
    measured_object_ids: list[str] = Field(default_factory=list, alias="measuredObjectIds", max_length=32)
    framed_object_ids: list[str] = Field(default_factory=list, alias="framedObjectIds", max_length=32)
    # Native pixel bounds (left, top, right, bottom) of each label and layout object measured on this frame.
    object_bounds: dict[str, tuple[float, float, float, float]] = Field(default_factory=dict, alias="objectBounds",
                                                                        max_length=96)


class VisualFinding(StrictModel):
    code: Literal["visual.frame_edge", "visual.offscreen", "visual.possible_clipping", "visual.unexpected_blank",
                  "visual.label_clipping", "visual.label_overlap", "visual.label_small", "visual.label_low_contrast",
                  "visual.layout_shift", "visual.unexpected_scale", "visual.object_missing", "visual.object_framing"]
    time: float = Field(ge=0)
    node_id: str | None = Field(default=None, alias="nodeId")
    related_node_id: str | None = Field(default=None, alias="relatedNodeId")
    evidence: Literal["pixels", "estimated_geometry", "pixels_and_estimate", "native_bounds", "pixels_and_native_label",
                      "native_layout", "native_layout_and_estimate"]
    message: str
    resolution: str
    bounds_px: tuple[float, float, float, float] | None = Field(default=None, alias="boundsPx")
    related_bounds_px: tuple[float, float, float, float] | None = Field(default=None, alias="relatedBoundsPx")
    contrast_ratio: float | None = Field(default=None, alias="contrastRatio", ge=1)
    backdrop_color: str | None = Field(default=None, alias="backdropColor", pattern=r"^#[0-9a-f]{6}$")
    reference_time: float | None = Field(default=None, alias="referenceTime", ge=0)
    reference_bounds_px: tuple[float, float, float, float] | None = Field(default=None, alias="referenceBoundsPx")


class NativeLabel(StrictModel):
    node_id: str = Field(alias="nodeId")
    bounds: tuple[float, float, float, float]
    paint: tuple[float, float, float, float] | None = None
    settled: bool


class NativeLayoutObject(StrictModel):
    node_id: str = Field(alias="nodeId")
    bounds: tuple[float, float, float, float] | None
    epoch: int = Field(ge=0)


class NativeLabelFrame(StrictModel):
    index: int = Field(ge=0)
    requested_time: float = Field(alias="requestedTime", ge=0)
    reasons: list[str]
    labels: list[NativeLabel] = Field(max_length=64)
    objects: list[NativeLayoutObject] = Field(default_factory=list, max_length=32)
    scene_time: float | None = Field(default=None, alias="sceneTime", ge=0)


class NativeLabelTrace(StrictModel):
    ir_digest: str = Field(alias="irDigest")
    frame_count: int = Field(alias="frameCount", ge=0, le=300_000)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    truncated: bool
    layout_truncated: bool = Field(default=False, alias="layoutTruncated")
    frames: list[NativeLabelFrame] = Field(max_length=12)


class VisualCheck(StrictModel):
    name: str
    status: Literal["checked", "findings", "not_run", "incomplete"]
    detail: str


class VisualReport(StrictModel):
    schema_version: Literal["m2m.visual.v1"] = Field(default="m2m.visual.v1", alias="schemaVersion")
    status: VisualStatus
    ir_digest: str | None = Field(default=None, alias="irDigest")
    samples: list[FrameSample] = Field(default_factory=list, max_length=12)
    findings: list[VisualFinding] = Field(default_factory=list, max_length=24)
    checks: list[VisualCheck]
    omitted_findings: int = Field(default=0, alias="omittedFindings", ge=0)

    @classmethod
    def not_run(cls, detail: str, ir_digest: str | None) -> VisualReport:
        return cls(status="not_run", irDigest=ir_digest, checks=[
            VisualCheck(name="sampled_frames", status="not_run", detail=detail),
            VisualCheck(name="vision", status="not_run", detail="No vision model was called."),
        ])
