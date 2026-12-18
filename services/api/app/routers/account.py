"""What the signed-in account stores, so people can see their quota and free space."""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.background import BackgroundTask

from ..account_context import account_id
from ..account_lifecycle import ExportBusy, WrongPassword, change_password, delete_account, export_account, verify_password
from ..account_quotas import RENDER_ARTIFACT_BYTES, storage_limit, storage_usage
from ..browser_sessions import COOKIE
from ..db import session_scope
from ..models import ProjectRecord, RenderJobRecord
from ..rendering import RenderStillActive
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


def _signed_in(request: Request):
    account = getattr(request.state, "account", None)
    if account is None:
        raise HTTPException(404, "Account settings are available when signed in to a hosted workspace.")
    return account


class PasswordChange(BaseModel):
    current_password: str = Field(alias="currentPassword", min_length=1, max_length=256)
    new_password: str = Field(alias="newPassword", min_length=1, max_length=256)


@router.post("/api/account/password", status_code=204)
def update_password(request: Request, body: PasswordChange) -> Response:
    """Change the password; every other browser signed in to this account is signed out."""
    account = _signed_in(request)
    try:
        change_password(account.id, request.cookies.get(COOKIE), body.current_password, body.new_password)
    except WrongPassword as error:
        raise HTTPException(403, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    return Response(status_code=204)


@router.get("/api/account/export", response_model=None)
def download_my_data(request: Request) -> FileResponse:
    """Everything this account stores, as one ZIP: projects, scenes, revisions, uploads, renders and their MP4s."""
    account = _signed_in(request)
    try:
        path = export_account(account.id)
    except ExportBusy as error:
        raise HTTPException(429, str(error)) from error
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    name = f"manim-studio-{account.username}-{datetime.now(UTC):%Y%m%d}.zip"
    return FileResponse(path, media_type="application/zip", filename=name,
                        background=BackgroundTask(path.unlink, missing_ok=True))


class AccountDeletion(BaseModel):
    password: str = Field(min_length=1, max_length=256)
    confirm_username: str = Field(alias="confirmUsername", min_length=1, max_length=80)


@router.post("/api/account/delete", status_code=204)
def delete_my_account(request: Request, body: AccountDeletion, response: Response) -> None:
    """Permanently delete the account with all its projects, uploads, renders, templates, AI runs and sessions."""
    account = _signed_in(request)
    if body.confirm_username.strip().lower() != account.username:
        raise HTTPException(422, "Type your username exactly to confirm deletion.")
    if not verify_password(account.password_hash, body.password):
        raise HTTPException(403, "The password is incorrect.")
    try:
        delete_account(account.id)
    except RenderStillActive as error:
        raise HTTPException(409, str(error)) from error
    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict", path="/")
