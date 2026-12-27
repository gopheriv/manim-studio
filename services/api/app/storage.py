from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from .account_context import account_id, hosted_mode
from .account_quotas import ensure_storage_space, lock_account
from .config import get_settings
from .db import database_url, engine_for_url, session_scope
from .graph_patches import (
    CommitScenePatch,
    CommittedScenePatch,
    InvalidPatch,
    PatchApplication,
    PatchConflict,
    ScenePatchRevision,
    apply_graph_patch,
)
from .models import ProjectRecord, ProjectRevisionRecord
from .proposal_runs import record_proposal_approval
from .schemas import ProjectDocument, ProjectSummary, SceneDocument

_legacy_lock = threading.Lock()
_legacy_imported: set[str] = set()
_sqlite_write_lock = threading.RLock()


@contextmanager
def _sqlite_write_guard() -> Iterator[None]:
    if engine_for_url().dialect.name == "sqlite":
        with _sqlite_write_lock:
            yield
    else:
        yield


def data_root() -> Path:
    return get_settings().data_dir


def projects_dir() -> Path:
    """Legacy JSON location retained for one-time, non-destructive import."""
    return data_root() / "projects"


def import_legacy_projects(*, administrator: bool = False) -> None:
    if hosted_mode() and not administrator:
        return
    key = str(database_url())
    with _legacy_lock:
        if key in _legacy_imported:
            return
        legacy_dir = projects_dir()
        if legacy_dir.is_dir():
            candidates: list[ProjectDocument] = []
            for path in legacy_dir.glob("*.json"):
                try:
                    candidates.append(ProjectDocument.model_validate_json(path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
            if candidates:
                with session_scope() as session:
                    for project in candidates:
                        if session.get(ProjectRecord, project.id) is None:
                            session.add(_project_record(project))
        _legacy_imported.add(key)


def _project_totals(project: ProjectDocument) -> dict[str, int]:
    # A legacy document with no scene array opens as one synthesized main scene.
    asset_bytes = sum(asset.size_bytes or 0 for asset in project.assets)
    if asset_bytes > 2**63 - 1:
        raise ValueError("Project asset byte total exceeds database capacity.")
    return {"asset_bytes": asset_bytes, "scene_count": max(1, len(project.scenes))}


def _project_record(project: ProjectDocument) -> ProjectRecord:
    project = _canonical_project(project)
    payload = project.model_dump(mode="json", by_alias=True)
    return ProjectRecord(
        id=project.id,
        name=project.name,
        schema_version=project.schema_version,
        document=payload,
        **_project_totals(project),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _canonical_project(project: ProjectDocument) -> ProjectDocument:
    scenes = list(project.scenes)
    active_scene_id = project.active_scene_id
    if not scenes:
        active_scene_id = active_scene_id or str(uuid5(NAMESPACE_URL, f"manim-studio:{project.id}:scene:main"))
        scenes = [SceneDocument(
            id=active_scene_id,
            name=project.name,
            graph=project.graph,
            timeline=project.timeline,
            chapters=project.chapters,
            rendererConfig=project.scene,
            createdAt=project.created_at,
            updatedAt=project.updated_at,
        )]
    active = next((scene for scene in scenes if scene.id == active_scene_id), None)
    if active is None:
        active = scenes[0]
        active_scene_id = active.id
    active_index = scenes.index(active)
    active = active.model_copy(update={
        "graph": project.graph,
        "timeline": project.timeline,
        "chapters": project.chapters,
        "renderer_config": project.scene,
        "updated_at": project.updated_at,
    })
    scenes[active_index] = active
    return project.model_copy(update={
        "scenes": scenes,
        "active_scene_id": active_scene_id,
        "graph": active.graph,
        "timeline": active.timeline,
        "scene": active.renderer_config,
    })


def save_project(project: ProjectDocument, expected_updated_at: datetime | None = None) -> ProjectDocument:
    """Stores the project. With `expected_updated_at`, only when nobody saved it since that version was read."""
    import_legacy_projects()
    with _sqlite_write_guard(), session_scope() as session:
        owner = account_id.get()
        if owner is not None:
            lock_account(session, owner)
        record = session.scalar(select(ProjectRecord).where(ProjectRecord.id == project.id).with_for_update())
        if record is None:
            project = _canonical_project(project)
            session.add(_project_record(project))
            try:
                session.flush()
            except IntegrityError as error:
                raise PatchConflict("That project ID cannot be used. Create a new project and retry.") from error
        else:
            stored = ProjectDocument.model_validate(record.document)
            if expected_updated_at is not None and stored.updated_at != expected_updated_at:
                raise PatchConflict("This project was saved in another window after you opened it.")
            inherited: dict[str, object] = {}
            for field_name in ("scenes", "active_scene_id", "assets", "source_version"):
                if field_name not in project.model_fields_set or field_name == "assets":
                    inherited[field_name] = getattr(stored, field_name)
            if inherited:
                project = project.model_copy(update=inherited)
            project = _canonical_project(project)
            record.name = project.name
            record.schema_version = project.schema_version
            record.document = project.model_dump(mode="json", by_alias=True)
            record.updated_at = project.updated_at
            totals = _project_totals(project)
            record.asset_bytes = totals["asset_bytes"]
            record.scene_count = totals["scene_count"]
    return project


@contextmanager
def edit_project_assets(project_id: str, additional_bytes: int = 0):
    """Serialize asset quota and changes to the project document in one unit of work."""
    with _sqlite_write_guard(), session_scope() as session:
        if owner := account_id.get():
            if additional_bytes:
                ensure_storage_space(session, owner, additional_bytes)
            else:
                lock_account(session, owner)
        record = session.scalar(select(ProjectRecord).where(ProjectRecord.id == project_id).with_for_update())
        if record is None:
            raise LookupError("Project not found")
        project = ProjectDocument.model_validate(record.document)
        yield project.assets
        totals = _project_totals(project)
        record.asset_bytes = totals["asset_bytes"]
        record.scene_count = totals["scene_count"]
        record.updated_at = datetime.now(UTC)
        # The document keeps its own time: a save never replaces the files, so adding one is no conflict for an open editor.
        record.document = project.model_dump(mode="json", by_alias=True)


def project_exists(project_id: str) -> bool:
    import_legacy_projects()
    with session_scope() as session:
        return session.scalar(select(ProjectRecord.id).where(ProjectRecord.id == project_id)) is not None


def list_project_summaries() -> list[ProjectSummary]:
    import_legacy_projects()
    with session_scope() as session:
        rows = session.execute(select(
            ProjectRecord.id, ProjectRecord.name, ProjectRecord.updated_at, ProjectRecord.scene_count,
        ).order_by(ProjectRecord.updated_at.desc(), ProjectRecord.id.desc()))
        return [
            ProjectSummary(id=row.id, name=row.name, sceneCount=row.scene_count,
                           updatedAt=row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=UTC))
            for row in rows
        ]


def get_project(project_id: str) -> ProjectDocument | None:
    import_legacy_projects()
    with session_scope() as session:
        record = session.get(ProjectRecord, project_id)
        return _canonical_project(ProjectDocument.model_validate(record.document)) if record else None


def list_projects() -> list[ProjectDocument]:
    import_legacy_projects()
    with session_scope() as session:
        records = session.scalars(select(ProjectRecord).order_by(ProjectRecord.updated_at.desc())).all()
        return [_canonical_project(ProjectDocument.model_validate(record.document)) for record in records]


def commit_scene_patch(project_id: str, scene_id: str, request: CommitScenePatch, *,
                       verify: Callable[[PatchApplication], None] | None = None) -> CommittedScenePatch:
    """Atomically update the saved scene and append its approved revision."""
    import_legacy_projects()
    with session_scope() as session:
        record = session.get(ProjectRecord, project_id)
        if record is None:
            raise LookupError("Project not found")
        project = _canonical_project(ProjectDocument.model_validate(record.document))
        scene = next((item for item in project.scenes if item.id == scene_id), None)
        if scene is None:
            raise LookupError("Scene not found")
        if request.expected_updated_at != project.updated_at:
            raise PatchConflict("The saved project changed. Reopen it and request a new proposal.")
        if not request.patch.operations:
            raise InvalidPatch("An empty proposal does not create a saved revision.")
        application = PatchApplication(
            graph=scene.graph, timeline=scene.timeline, scene=scene.renderer_config,
            projectId=project_id, sceneId=scene_id, patch=request.patch, proposalRunId=request.proposal_run_id,
        )
        if verify is not None:
            verify(application)
        candidate = apply_graph_patch(application)
        now = datetime.now(UTC)
        next_scene = scene.model_copy(update={"graph": candidate.graph, "timeline": candidate.timeline,
                                              "renderer_config": candidate.scene, "updated_at": now})
        next_project = project.model_copy(update={
            "scenes": [next_scene if item.id == scene_id else item for item in project.scenes],
            "updated_at": now,
        })
        if project.active_scene_id == scene_id:
            next_project = next_project.model_copy(update={"graph": candidate.graph, "timeline": candidate.timeline,
                                                           "scene": candidate.scene})
        changed = session.execute(update(ProjectRecord).where(
            ProjectRecord.id == project_id, ProjectRecord.updated_at == record.updated_at,
        ).values(document=next_project.model_dump(mode="json", by_alias=True), updated_at=now, **_project_totals(next_project))
            .execution_options(synchronize_session=False))
        if changed.rowcount != 1:
            raise PatchConflict("The saved project changed while applying the proposal.")
        parent_id = session.scalar(select(ProjectRevisionRecord.id).where(
            ProjectRevisionRecord.project_id == project_id, ProjectRevisionRecord.scene_id == scene_id,
        ).order_by(ProjectRevisionRecord.applied_at.desc(), ProjectRevisionRecord.id.desc()).limit(1))
        revision = ScenePatchRevision(id=str(uuid4()), parent_id=parent_id, base_revision=request.patch.base_revision,
                                      ir_digest=candidate.ir_digest, applied_at=now, patch=request.patch, scene=next_scene)
        record_proposal_approval(session, application, candidate.ir_digest, committed_revision_id=revision.id)
        session.add(ProjectRevisionRecord(
            id=revision.id, project_id=project_id, scene_id=scene_id, parent_id=parent_id,
            base_revision=revision.base_revision, ir_digest=revision.ir_digest, applied_at=now,
            patch=revision.patch.model_dump(mode="json", by_alias=True),
            scene_document=next_scene.model_dump(mode="json", by_alias=True),
        ))
    return CommittedScenePatch(graph=candidate.graph, timeline=candidate.timeline, scene=candidate.scene,
                               mathFindings=candidate.math_findings,
                               ir_digest=candidate.ir_digest, project=next_project, revision=revision)


def list_scene_patch_revisions(project_id: str, scene_id: str) -> list[ScenePatchRevision]:
    import_legacy_projects()
    with session_scope() as session:
        record = session.get(ProjectRecord, project_id)
        if record is None:
            raise LookupError("Project not found")
        project = _canonical_project(ProjectDocument.model_validate(record.document))
        if not any(scene.id == scene_id for scene in project.scenes):
            raise LookupError("Scene not found")
        rows = session.scalars(select(ProjectRevisionRecord).where(
            ProjectRevisionRecord.project_id == project_id, ProjectRevisionRecord.scene_id == scene_id,
        ).order_by(ProjectRevisionRecord.applied_at.desc(), ProjectRevisionRecord.id.desc()).limit(30))
        return [ScenePatchRevision(id=row.id, parent_id=row.parent_id, base_revision=row.base_revision,
                                   ir_digest=row.ir_digest, applied_at=row.applied_at if row.applied_at.tzinfo else row.applied_at.replace(tzinfo=UTC),
                                   patch=row.patch, scene=row.scene_document) for row in rows]


def delete_project(project_id: str, *, remove_assets: Callable[[ProjectDocument], None] | None = None) -> bool:
    import_legacy_projects()
    with _sqlite_write_guard(), session_scope() as session:
        if owner := account_id.get():
            lock_account(session, owner)
        record = session.scalar(select(ProjectRecord).where(ProjectRecord.id == project_id).with_for_update())
        if record is None:
            return False
        if remove_assets is not None:
            remove_assets(ProjectDocument.model_validate(record.document))
        session.delete(record)
    return True
