from __future__ import annotations

import os

from celery import Celery

redis_url = os.environ.get("MANIM_STUDIO_REDIS_URL", "redis://127.0.0.1:6379/0")
celery_app = Celery("manim_studio", broker=redis_url)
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
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 3600, "socket_connect_timeout": 2, "socket_timeout": 2},
)
