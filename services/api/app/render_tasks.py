from __future__ import annotations

from .celery_app import celery_app
from .rendering import RenderManager

worker_manager = RenderManager(queue_mode="worker")


@celery_app.task(name="manim_studio.render_job", acks_late=True, reject_on_worker_lost=True)
def render_job(job_id: str) -> str:
    result = worker_manager.run_queued(job_id)
    return result.status if result is not None else "missing"
