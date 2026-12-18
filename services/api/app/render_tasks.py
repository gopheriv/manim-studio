"""Celery render worker tasks with bounded jittered retry backoff and request-ID propagation."""
from __future__ import annotations

import random

from .account_quotas import RenderAccountBusy
from .celery_app import celery_app
from .observability.logging import bind_request_id
from .rendering import RenderManager

worker_manager = RenderManager(queue_mode="worker")
_MAX_BUSY_RETRIES = 60


def _busy_retry_countdown(retries: int) -> float:
    base = min(60.0, 5.0 * (1.25 ** min(retries, 12)))
    return round(base + random.uniform(0.0, 2.0), 2)


@celery_app.task(
    name="manim_studio.render_job",
    acks_late=True,
    reject_on_worker_lost=True,
    bind=True,
    max_retries=_MAX_BUSY_RETRIES,
)
def render_job(self, job_id: str) -> str:
    headers = getattr(self.request, "headers", None) or {}
    req_id = headers.get("request_id") if isinstance(headers, dict) else None
    with bind_request_id(req_id if isinstance(req_id, str) and req_id else None):
        try:
            result = worker_manager.run_queued(job_id)
        except RenderAccountBusy as error:
            countdown = _busy_retry_countdown(int(getattr(self.request, "retries", 0) or 0))
            raise self.retry(exc=error, countdown=countdown) from error
        return result.status if result is not None else "missing"
