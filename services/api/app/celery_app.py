"""Celery application configuration with worker resilience, time limits, and leak protection."""
from __future__ import annotations

from celery import Celery

from .config import get_settings, render_ceiling_seconds

_settings = get_settings()
_render_timeout = render_ceiling_seconds("worker", _settings.render.timeout_seconds)

celery_app = Celery("manim_studio", broker=_settings.render.redis_url)
celery_app.conf.update(
    task_default_queue="manim-renders",
    task_routes={"manim_studio.render_job": {"queue": "manim-renders"}},
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_ignore_result=True,
    task_track_started=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_soft_time_limit=_render_timeout + 120,
    task_time_limit=_render_timeout + 180,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=_settings.render.celery_max_tasks_per_child,
    worker_send_task_events=True,
    broker_connection_retry=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600, "socket_connect_timeout": 2, "socket_timeout": 2},
)
