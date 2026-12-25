"""Stable render-history pagination, projecting only the response fields on the database server."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import JSON, case, exists, func, literal, select, tuple_, type_coerce
from sqlalchemy.orm import Session

from ..models import RenderJobRecord as Job
from .models import RenderJob

PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
Boundary = tuple[datetime, str]

# SQLite can extract all these values in one JSON walk. The findings *count*, not the findings or
# manifest, is fetched separately. PostgreSQL's JSON path operator likewise returns only the selected data.
_FIELDS = {
    "render_stage": ("renderStage",),
    "attempt": ("renderAttempts",),
    "scene_id": ("sceneId",),
    "revision": ("revision",),
    "scene_name": ("sceneName",),
    "diagnostics": ("diagnostics",),
    "visual_status": ("manifest", "visualReport", "status"),
    "omitted": ("manifest", "visualReport", "omittedFindings"),
    "budget_seconds": ("renderBudgetSeconds",),
    "budget_deadline": ("renderBudgetDeadline",),
    "has_audio": ("hasAudio",),
    "has_subtitles": ("hasSubtitles",),
    "progress": ("progress",),
    "reused": ("reused",),
    "renderer_backend": ("rendererBackend",),
    "formulas": ("formulas",),
    "render_range": ("renderRange",),
}


def encode_cursor(project_id: str, job: RenderJob) -> str:
    return f"{project_id}|{job.created_at.isoformat()}|{job.id}"


def decode_cursor(project_id: str, cursor: str) -> Boundary:
    try:
        project, timestamp, key = cursor.split("|")
        when = datetime.fromisoformat(timestamp)
        if project != project_id or str(UUID(key)) != key:
            raise ValueError()
        # SQLite stores UTC without a suffix; PostgreSQL returns an aware timestamptz.
        return (when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)), key
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid render history cursor for this project.") from exc


def history_statement(dialect: str, project_id: str, limit: int, before: Boundary | None = None):
    """The outer SELECT is an ORM-scoped query, so StudioSession still applies the owner filter."""
    document = Job.request_data
    if dialect == "sqlite":
        values = func.json_extract(document, *("$." + ".".join(path) for path in _FIELDS.values()))
        count = func.json_array_length(document, "$.manifest.visualReport.findings")
        # Canonical manifests have a schema version. Also preserve has_manifest for older nonempty objects.
        has_content = exists(select(literal(1)).select_from(func.json_each(document, "$.manifest").table_valued("key")))
        present = case((func.json_type(document, "$.manifest.schemaVersion").is_not(None), True),
                       (func.json_type(document, "$.manifest") == "object", has_content), else_=False)
    elif dialect == "postgresql":
        values = func.json_build_array(*(document[path] for path in _FIELDS.values()))
        findings = document[("manifest", "visualReport", "findings")]
        count = case((func.json_typeof(findings) == "array", func.json_array_length(findings)), else_=0)
        manifest = document["manifest"]
        has_content = exists(select(literal(1)).select_from(func.json_object_keys(manifest).table_valued("key")))
        present = case((document[("manifest", "schemaVersion")].as_string().is_not(None), True),
                       (func.json_typeof(manifest) == "object", has_content), else_=False)
    else:
        raise ValueError(f"Unsupported render history database: {dialect}")
    statement = select(
        Job.id, Job.status, Job.created_at, Job.updated_at, Job.message, Job.project_id,
        type_coerce(values, JSON).label("brief"), count.label("finding_count"), present.label("has_manifest"),
    ).where(Job.project_id == project_id)
    if before is not None:
        when, key = before
        statement = statement.where(tuple_(Job.created_at, Job.id) < (when, key))
    return statement.order_by(Job.created_at.desc(), Job.id.desc()).limit(limit)


def list_history(session: Session, project_id: str, *, limit: int, before: Boundary | None) -> list[RenderJob]:
    if not 1 <= limit <= MAX_PAGE_SIZE + 1:  # One lookahead row lets the route omit a spurious final link.
        raise ValueError("Invalid render history page size.")
    rows = session.execute(history_statement(session.get_bind().dialect.name, project_id, limit, before))
    jobs = []
    for row in rows:
        fields: dict[str, Any] = dict(zip(_FIELDS, row.brief, strict=True))
        render_stage = fields.pop("render_stage")
        count = (row.finding_count or 0) + (fields.pop("omitted") or 0)
        fields.update(diagnostics=fields["diagnostics"] or [], has_audio=bool(fields["has_audio"]),
                      has_subtitles=bool(fields["has_subtitles"]),
                      renderer_backend=fields["renderer_backend"] or "cairo")
        stage = (render_stage or "running") if row.status == "running" else (
            "completed" if row.status == "succeeded" else row.status)
        jobs.append(RenderJob(id=row.id, status=row.status, stage=stage, created_at=row.created_at,
                              updated_at=row.updated_at, message=row.message, project_id=row.project_id,
                              has_manifest=bool(row.has_manifest), visual_finding_count=count, **fields))
    return jobs
