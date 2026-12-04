"""Celery task boundary for the Agent core."""

from __future__ import annotations

import os
from typing import Any

from celery import Celery

from video_review_agent.runtime import AgentRequest, run_agent_task


celery_app = Celery(
    "creator_review",
    broker=os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0"),
    backend=os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1"),
)


@celery_app.task(name="creator_review.run_agent_task")
def run_review_task(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute one review request inside a worker process."""

    return run_agent_task(AgentRequest(**payload))
