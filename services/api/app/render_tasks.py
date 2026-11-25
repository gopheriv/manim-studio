from __future__ import annotations

from .account_quotas import RenderAccountBusy
from .celery_app import celery_app
from .rendering import RenderManager

worker_manager = RenderManager(queue_mode="worker")


@celery_app.task(name="manim_studio.render_job", acks_late=True, reject_on_worker_lost=True, bind=True, max_retries=None)
def render_job(self, job_id: str) -> str:
    try:
        result = worker_manager.run_queued(job_id)
    except RenderAccountBusy as error:
        raise self.retry(exc=error, countdown=5) from error
    return result.status if result is not None else "missing"
