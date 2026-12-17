"""Durable quota decisions serialized by account, shared by API and render workers."""
from __future__ import annotations

import math
import os
import threading
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_CEILING, Decimal, InvalidOperation
from uuid import uuid4

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from .account_context import account_id
from .db import session_scope
from .errors import ForbiddenError, QuotaExceededError, ServiceUnavailableError
from .models import AccountRecord, DailyUsageRecord, ProjectRecord, RenderJobRecord, RenderSlotRecord


class RenderAccountBusy(Exception):
    pass


def _limit(name: str, default: int) -> int:
    value = int(os.environ.get(f"MANIM_STUDIO_ACCOUNT_{name}", str(default)))
    if value <= 0:
        raise ValueError(f"MANIM_STUDIO_ACCOUNT_{name} must be positive.")
    return value


def lock_account(session: Session, owner: str) -> None:
    # An UPDATE locks the account row on PostgreSQL and starts a write transaction on SQLite.
    changed = session.execute(update(AccountRecord).where(AccountRecord.id == owner, AccountRecord.disabled.is_(False))
                              .values(disabled=False)).rowcount
    if changed != 1:
        raise ForbiddenError("This account is disabled.")


def _render_count(session: Session, owner: str, status: str) -> int:
    query = select(func.count()).select_from(RenderJobRecord).where(
        RenderJobRecord.owner_id == owner, RenderJobRecord.status == status,
    )
    return session.scalar(query) or 0


def admit_queued_render(session: Session, owner: str) -> None:
    lock_account(session, owner)
    limit = _limit("QUEUED_RENDERS", 4)
    if _render_count(session, owner, "queued") >= limit:
        raise QuotaExceededError(f"Your queue already has {limit} renders. Wait or cancel a render, then try again.")


def reserve_render_slot(session: Session, owner: str, lease_id: str, timeout: int) -> None:
    lock_account(session, owner)
    now = datetime.now(UTC)
    session.execute(delete(RenderSlotRecord).where(RenderSlotRecord.account_id == owner, RenderSlotRecord.expires_at <= now))
    active = session.scalar(select(func.count()).select_from(RenderSlotRecord).where(
        RenderSlotRecord.account_id == owner, RenderSlotRecord.id != lease_id,
    )) or 0
    if active >= _limit("ACTIVE_RENDERS", 1):
        raise RenderAccountBusy
    expiry = now + timedelta(seconds=4 * timeout + 60)
    lease = session.get(RenderSlotRecord, lease_id)
    if lease is None:
        session.add(RenderSlotRecord(id=lease_id, account_id=owner, expires_at=expiry))
    else:
        lease.expires_at = expiry


def release_render_slot(lease_id: str) -> None:
    with session_scope() as session:
        session.execute(delete(RenderSlotRecord).where(RenderSlotRecord.id == lease_id))


_preview_lock = threading.Lock()
_preview_times: dict[str, deque[float]] = {}


def admit_preview(clock=time.monotonic) -> None:
    """At most MANIM_STUDIO_ACCOUNT_PREVIEWS_PER_MINUTE preview frames per account (hosted mode).

    Each preview makes the API decode video the sandbox produced, outside the sandbox. Bounding the rate per account
    limits how many decode attempts one account can force (see docs/qa/ffmpeg-outside-sandbox.md). The window is per
    API process, which is the single API instance that Compose runs."""
    owner = account_id.get()
    if owner is None:
        return
    limit, now = _limit("PREVIEWS_PER_MINUTE", 20), clock()
    with _preview_lock:
        recent = _preview_times.setdefault(owner, deque())
        while recent and now - recent[0] >= 60:
            recent.popleft()
        if len(recent) >= limit:
            retry = max(1, math.ceil(60 - (now - recent[0])))
            raise QuotaExceededError(
                "Too many preview requests for this account. Wait a minute, then try again.",
                headers={"Retry-After": str(retry)},
            )
        recent.append(now)
        if len(_preview_times) > 10_000:  # Forget idle accounts so the window stays bounded.
            for key in [key for key, times in _preview_times.items() if not times or now - times[-1] >= 60]:
                del _preview_times[key]


@contextmanager
def preview_slot(timeout: int) -> Iterator[None]:
    owner = account_id.get()
    if owner is None:
        yield
        return
    lease_id = str(uuid4())
    with session_scope() as session:
        try:
            reserve_render_slot(session, owner, lease_id, timeout)
        except RenderAccountBusy as error:
            raise QuotaExceededError("Your render slots are busy. Wait for a render to finish or cancel one.") from error
    try:
        yield
    finally:
        release_render_slot(lease_id)


def storage_limit() -> int:
    return _limit("STORAGE_BYTES", 2 * 1024 ** 3)


RENDER_ARTIFACT_BYTES = RenderJobRecord.request_data["manifest"]["verification"]["sizeBytes"].as_integer()


def storage_usage(session: Session, owner: str | None) -> tuple[int, int]:
    """Return (uploaded asset bytes, published render bytes) that count against the owner's quota."""
    projects = session.scalars(select(ProjectRecord.document).where(ProjectRecord.owner_id == owner))
    asset_bytes = sum(asset.get("sizeBytes", 0) for project in projects for asset in project.get("assets", []))
    renders = session.scalars(select(RENDER_ARTIFACT_BYTES).where(
        RenderJobRecord.owner_id == owner, RenderJobRecord.artifact_path.is_not(None),
    ))
    return asset_bytes, sum(size or 0 for size in renders)


def _gigabytes(size_bytes: int) -> str:
    return f"{size_bytes / 1024 ** 3:.2f} GB" if size_bytes >= 1024 ** 3 else f"{max(size_bytes, 0) / 1024 ** 2:.1f} MB"


STORAGE_FULL_ACTION = "Delete old renders or uploaded files under Storage in the History tab, then try again."


def ensure_storage_space(session: Session, owner: str, additional_bytes: int) -> None:
    lock_account(session, owner)
    used = sum(storage_usage(session, owner))
    limit = storage_limit()
    if used + additional_bytes > limit:
        raise QuotaExceededError(f"Your storage is full: {_gigabytes(used)} of {_gigabytes(limit)} used. {STORAGE_FULL_ACTION}")


def ensure_render_storage(session: Session, owner: str) -> None:
    """Refuse a render up front when no space is left, instead of failing after the whole render ran."""
    used = sum(storage_usage(session, owner))
    limit = storage_limit()
    if used >= limit:
        raise QuotaExceededError(
            f"Your storage is full: {_gigabytes(used)} of {_gigabytes(limit)} used, so a new MP4 "
            f"cannot be saved. {STORAGE_FULL_ACTION}"
        )


def _price(model: str, input_tokens: int, output_tokens: int) -> int:
    if model != os.environ.get("MANIM_STUDIO_ACCOUNT_BILLING_MODEL"):
        raise ServiceUnavailableError("AI billing is unavailable for the selected model. Contact the operator.")
    try:
        rates = [Decimal(os.environ[f"MANIM_STUDIO_MODEL_{kind}_USD_PER_MILLION"]) for kind in ("INPUT", "OUTPUT")]
        if not all(rate.is_finite() and rate > 0 for rate in rates):
            raise ValueError
    except (KeyError, ValueError, InvalidOperation) as error:
        raise ServiceUnavailableError("The operator must configure hosted AI billing rates.") from error
    return int((rates[0] * input_tokens + rates[1] * output_tokens).to_integral_value(rounding=ROUND_CEILING))


# Serialises shared-budget checks across API processes on PostgreSQL; any role may take an advisory lock.
_SHARED_AI_BUDGET_LOCK = 7_241_036_215


def shared_ai_budget() -> int | None:
    """MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL: one daily ceiling across every account, on top of the per-account cap."""
    value = os.environ.get("MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL", "").strip()
    if not value:
        return None
    limit = int(value)
    if limit <= 0:
        raise ValueError("MANIM_STUDIO_AI_MICROUSD_PER_DAY_TOTAL must be positive.")
    return limit


def _shared_ai_spent(session: Session, day: date) -> int:
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _SHARED_AI_BUDGET_LOCK})
    # On SQLite the account UPDATE in lock_account already holds the database's single write lock.
    return session.scalar(select(func.coalesce(func.sum(DailyUsageRecord.reserved_microusd), 0))
                          .where(DailyUsageRecord.day == day)) or 0


def _check_shared_ai_budget(session: Session, day: date, estimated: int) -> None:
    limit = shared_ai_budget()
    if limit is None:
        return
    if _shared_ai_spent(session, day) + estimated > limit:
        raise QuotaExceededError("Manim Studio's shared AI budget for today is used up. Try again after midnight UTC.")


def preflight_ai_call(model: str) -> None:
    owner = account_id.get()
    if owner is None:
        return
    _price(model, 0, 0)
    day = datetime.now(UTC).date()
    with session_scope() as session:
        lock_account(session, owner)
        usage = session.get(DailyUsageRecord, (owner, day))
        calls = usage.ai_calls if usage is not None else 0
        reserved = usage.reserved_microusd if usage is not None else 0
        if calls >= _limit("AI_CALLS_PER_DAY", 100):
            raise QuotaExceededError("You have reached your daily AI request limit. Try again after midnight UTC.")
        if reserved >= _limit("AI_MICROUSD_PER_DAY", 1_000_000):
            raise QuotaExceededError("This call would exceed your daily AI budget. Use a smaller request or try tomorrow.")
        limit = shared_ai_budget()
        if limit is not None and _shared_ai_spent(session, day) >= limit:
            raise QuotaExceededError("Manim Studio's shared AI budget for today is used up. Try again after midnight UTC.")


def release_ai_call(reservation: tuple[date, int] | None, model: str = "") -> None:
    owner = account_id.get()
    if owner is None or reservation is None:
        return
    day, estimated = reservation
    with session_scope() as session:
        lock_account(session, owner)
        usage = session.get(DailyUsageRecord, (owner, day))
        if usage is None:
            return
        usage.ai_calls = max(0, usage.ai_calls - 1)
        usage.reserved_microusd = max(0, usage.reserved_microusd - estimated)


def reserve_ai_call(model: str, input_tokens: int, output_tokens: int) -> tuple[date, int] | None:
    owner = account_id.get()
    if owner is None:
        return None
    estimated = _price(model, input_tokens, output_tokens)
    day = datetime.now(UTC).date()
    with session_scope() as session:
        lock_account(session, owner)
        usage = session.get(DailyUsageRecord, (owner, day))
        if usage is None:
            usage = DailyUsageRecord(account_id=owner, day=day, ai_calls=0, reserved_microusd=0)
            session.add(usage)
        if usage.ai_calls >= _limit("AI_CALLS_PER_DAY", 100):
            raise QuotaExceededError("You have reached your daily AI request limit. Try again after midnight UTC.")
        if usage.reserved_microusd + estimated > _limit("AI_MICROUSD_PER_DAY", 1_000_000):
            raise QuotaExceededError("This call would exceed your daily AI budget. Use a smaller request or try tomorrow.")
        session.flush()  # Count this account's row (new today or not) in the shared total.
        _check_shared_ai_budget(session, day, estimated)
        usage.ai_calls += 1
        usage.reserved_microusd += estimated
    return day, estimated


def settle_ai_call(reservation: tuple[date, int] | None, model: str, usage: object) -> None:
    owner = account_id.get()
    if owner is None or reservation is None or not isinstance(usage, dict):
        return  # Keep the conservative spend charge when the provider has not reported usage.
    tokens = (usage.get("input_tokens"), usage.get("output_tokens"))
    if any(type(value) is not int or value < 0 for value in tokens):
        return
    day, estimated = reservation
    actual = _price(model, *tokens)
    with session_scope() as session:
        session.execute(update(DailyUsageRecord).where(DailyUsageRecord.account_id == owner, DailyUsageRecord.day == day)
                        .values(reserved_microusd=DailyUsageRecord.reserved_microusd + actual - estimated))
