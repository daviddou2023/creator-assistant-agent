import os
from uuid import uuid4

import pytest
from redis import Redis

from app.progress import (
    parse_task_event,
    publish_task_event,
    task_stream_key,
)
from app.schemas import CurrentStep, EventType


@pytest.fixture
def progress_redis(monkeypatch):
    # 与 Celery broker 使用不同 Redis DB。
    redis_url = os.environ["TEST_PROGRESS_REDIS_URL"]

    monkeypatch.setenv(
        "PROGRESS_REDIS_URL",
        redis_url,
    )

    with Redis.from_url(
        redis_url,
        decode_responses=True,
    ) as client:
        client.ping()
        yield client


@pytest.fixture
def task_id(progress_redis):
    value = uuid4()

    yield value

    # 只删除本测试创建的 key。
    progress_redis.delete(task_stream_key(value))


def test_publish_event(progress_redis, task_id):
    event_id = publish_task_event(
        task_id=task_id,
        event_type=EventType.STEP_CHANGED,
        step=CurrentStep.PLANNING,
        message="正在规划",
    )

    entries = progress_redis.xrange(task_stream_key(task_id))

    assert len(entries) == 1

    stored_id, fields = entries[0]
    event = parse_task_event(stored_id, fields)

    assert stored_id == event_id
    assert event.task_id == task_id
    assert event.type == EventType.STEP_CHANGED
    assert event.step == CurrentStep.PLANNING
    assert event.message == "正在规划"
    assert progress_redis.ttl(task_stream_key(task_id)) > 0


def test_resume_excludes_last_seen_event(progress_redis, task_id):
    first_id = publish_task_event(
        task_id=task_id,
        event_type=EventType.STEP_CHANGED,
        step=CurrentStep.PLANNING,
        message="正在规划",
    )

    second_id = publish_task_event(
        task_id=task_id,
        event_type=EventType.STEP_CHANGED,
        step=CurrentStep.DATA_COLLECTION,
        message="正在采集",
    )

    batches = progress_redis.xread(
        streams={task_stream_key(task_id): first_id},
        count=100,
    )

    entries = batches[0][1]

    assert [event_id for event_id, _ in entries] == [second_id]


def test_task_streams_are_separate(progress_redis, task_id):
    other_task_id = uuid4()

    try:
        publish_task_event(
            task_id=task_id,
            event_type=EventType.WORKER_RECEIVED,
            message="任务一",
        )

        publish_task_event(
            task_id=other_task_id,
            event_type=EventType.WORKER_RECEIVED,
            message="任务二",
        )

        entries = progress_redis.xrange(task_stream_key(task_id))

        assert len(entries) == 1

        event_id, fields = entries[0]
        event = parse_task_event(event_id, fields)

        assert event.task_id == task_id
        assert event.message == "任务一"

    finally:
        progress_redis.delete(task_stream_key(other_task_id))