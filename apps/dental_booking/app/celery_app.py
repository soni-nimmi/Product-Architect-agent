"""Celery application — Redis broker and result backend."""

from __future__ import annotations

from celery import Celery

from app.core.config import load_settings

settings = load_settings()

celery_app = Celery(
    "dental_booking",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.tasks.notifications"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
)
