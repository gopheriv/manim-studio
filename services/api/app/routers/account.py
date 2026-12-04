"""What the signed-in account stores, so people can see their quota and free space."""
from __future__ import annotations

from fastapi import APIRouter
from sqlalchemy import select

from ..account_context import account_id
from ..account_quotas import RENDER_ARTIFACT_BYTES, storage_limit, storage_usage
from ..db import session_scope
from ..models import ProjectRecord, RenderJobRecord
from ..schemas import AccountStorage, StoredRender
from ..storage import import_legacy_projects

router = APIRouter()


@router.get("/api/account/storage", response_model=AccountStorage)
def account_storage() -> AccountStorage:
    """Quota use plus every stored MP4, including renders of deleted projects and unsaved drafts."""
    import_legacy_projects()
    owner = account_id.get()
    with session_scope() as session:
        asset_bytes, render_bytes = storage_usage(session, owner)
        rows = session.execute(
            select(RenderJobRecord.id, RenderJobRecord.project_id, ProjectRecord.name, RenderJobRecord.request_data["sceneName"].as_string(),
                   RenderJobRecord.quality, RenderJobRecord.created_at, RENDER_ARTIFACT_BYTES)
            .outerjoin(ProjectRecord, ProjectRecord.id == RenderJobRecord.project_id)
            .where(RenderJobRecord.owner_id == owner, RenderJobRecord.artifact_path.is_not(None))
            .order_by(RenderJobRecord.created_at.desc())
        ).all()
    renders = [StoredRender(id=job_id, projectId=project_id, projectName=project_name, sceneName=scene_name, quality=quality,
                            createdAt=created_at, sizeBytes=size or 0, artifactUrl=f"/api/renders/{job_id}/artifacts")
               for job_id, project_id, project_name, scene_name, quality, created_at, size in rows]
    return AccountStorage(usedBytes=asset_bytes + render_bytes, assetBytes=asset_bytes, renderBytes=render_bytes,
                          limitBytes=storage_limit() if owner is not None else None, renders=renders)
