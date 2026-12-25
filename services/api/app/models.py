from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .project_storage_schema import ASSET_BYTES_CHECK_V9, SCENE_COUNT_CHECK_V9


class Base(DeclarativeBase):
    pass


class AccountRecord(Base):
    __tablename__ = "accounts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(160), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class BrowserSessionRecord(Base):
    __tablename__ = "browser_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class AccountTokenRecord(Base):
    """A single-use, expiring link token: an operator invite or password reset. Only its SHA-256 is stored."""
    __tablename__ = "account_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DailyUsageRecord(Base):
    __tablename__ = "account_daily_usage"

    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    ai_calls: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    reserved_microusd: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)


class RenderSlotRecord(Base):
    __tablename__ = "account_render_slots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    account_id: Mapped[str] = mapped_column(String(36), ForeignKey("accounts.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class OwnedRecord:
    owner_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("accounts.id"), index=True)


class ProjectRecord(OwnedRecord, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    scene_count: Mapped[int] = mapped_column(
        CheckConstraint(SCENE_COUNT_CHECK_V9, name="ck_projects_scene_count"), nullable=False, default=1, server_default=text("1"),
    )
    asset_bytes: Mapped[int] = mapped_column(
        BigInteger, CheckConstraint(ASSET_BYTES_CHECK_V9, name="ck_projects_asset_bytes"),
        nullable=False, default=0, server_default=text("0"),
    )


# Exact, transactionally maintained projections for list and quota reads. The quoted
# server defaults also permit ALTER TABLE on legacy databases before backfilling them.
Index("ix_projects_owner_updated", ProjectRecord.owner_id, ProjectRecord.updated_at, ProjectRecord.id)


class ProjectRevisionRecord(OwnedRecord, Base):
    __tablename__ = "project_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    scene_id: Mapped[str] = mapped_column(String(36), nullable=False)
    parent_id: Mapped[str | None] = mapped_column(String(36))
    base_revision: Mapped[str] = mapped_column(String(64), nullable=False)
    ir_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    patch: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    scene_document: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    applied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


Index("ix_project_revisions_scene_time", ProjectRevisionRecord.project_id, ProjectRevisionRecord.scene_id,
      ProjectRevisionRecord.applied_at)


class RenderJobRecord(OwnedRecord, Base):
    __tablename__ = "render_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    quality: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    task_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    artifact_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    logs_path: Mapped[str] = mapped_column(Text, nullable=False)


Index("ix_render_jobs_project_created", RenderJobRecord.project_id, RenderJobRecord.created_at, RenderJobRecord.id)
Index("ix_render_jobs_owner_status", RenderJobRecord.owner_id, RenderJobRecord.status)
Index("ix_render_jobs_active_recovery", RenderJobRecord.status, RenderJobRecord.updated_at, RenderJobRecord.id,
      sqlite_where=text("status = 'queued' OR status = 'running'"),
      postgresql_where=text("status = 'queued' OR status = 'running'"))


class RenderSubmissionRecord(Base):
    __tablename__ = "render_submissions"

    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    job_id: Mapped[str] = mapped_column(String(36), ForeignKey("render_jobs.id", ondelete="CASCADE"), nullable=False, unique=True)


class ProposalRunRecord(OwnedRecord, Base):
    __tablename__ = "proposal_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    context: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    failure_status: Mapped[int | None]


Index("ix_proposal_runs_status_expires", ProposalRunRecord.status, ProposalRunRecord.expires_at)


class SavedComponentRecord(OwnedRecord, Base):
    __tablename__ = "saved_components"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    document: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
