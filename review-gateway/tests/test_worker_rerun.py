from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.models import Task, User
from app.schemas import TaskStatus
from app.security import hash_password
from worker.tasks import run_review_task


@pytest.fixture
def succeeded_parent_and_child(db_session):
    now = datetime.now(timezone.utc)
    user = User(
        username="worker-test-user",
        password_hash=hash_password("password"),
    )
    db_session.add(user)
    db_session.flush()

    parent = Task(
        user_id=user.id,
        video_input="https://www.bilibili.com/video/BV1HgHP6BEjj",
        user_question="为什么点赞率不低，但评论很少？",
        status=TaskStatus.SUCCEEDED.value,
        result={
            "report": "父任务测试报告",
            "summary": "父任务摘要",
            "evidence": [],
            "hypotheses": [],
            "data_limitations": [],
            "comment_counts": {},
        },
        created_at=now,
        updated_at=now,
    )
    db_session.add(parent)
    db_session.flush()

    child = Task(
        user_id=user.id,
        parent_task_id=parent.id,
        video_input=parent.video_input,
        user_question=(
            f"{parent.user_question}\n"
            "用户纠偏：这是一条长视频，请结合视频时长重新分析。"
        ),
        idempotency_key=str(uuid4()),
        request_fingerprint="worker-rerun-test",
        status=TaskStatus.PENDING.value,
        created_at=now,
        updated_at=now,
    )
    db_session.add(child)
    db_session.commit()
    db_session.refresh(child)
    return child


def test_worker_passes_correction_to_agent(
    db_session,
    succeeded_parent_and_child,
):
    child = succeeded_parent_and_child

    fake_result = {
        "report": "重跑后的报告",
        "summary": "重跑摘要",
        "evidence": ["新的证据"],
        "hypotheses": [],
        "data_limitations": [],
        "comment_counts": {},
    }

    with (
        patch(
            "worker.tasks.run_agent_review",
            return_value=fake_result,
        ) as mocked_agent,
        patch(
            "worker.tasks.publish_task_event",
            return_value="test-event-id",
        ),
    ):
        run_review_task(str(child.id))

    mocked_agent.assert_called_once()

    agent_input = mocked_agent.call_args.args[0]

    assert agent_input.task_id == child.id
    assert agent_input.parent_task_id == child.parent_task_id
    assert "用户纠偏" in agent_input.user_question

    db_session.expire_all()

    updated = db_session.get(Task, child.id)

    assert updated.status == TaskStatus.SUCCEEDED.value
    assert updated.result["report"] == "重跑后的报告"


def test_worker_saves_agent_failure_on_child_task(
    db_session,
    succeeded_parent_and_child,
):
    child = succeeded_parent_and_child

    with (
        patch(
            "worker.tasks.run_agent_review",
            side_effect=RuntimeError("模拟 Agent 执行失败"),
        ),
        patch(
            "worker.tasks.publish_task_event",
            return_value="test-event-id",
        ),
    ):
        run_review_task(str(child.id))

    db_session.expire_all()
    updated = db_session.get(Task, child.id)

    assert updated.status == TaskStatus.FAILED.value
    assert updated.error["code"] == "AGENT_EXECUTION_FAILED"
    assert updated.error["message"] == "模拟 Agent 执行失败"
    assert updated.finished_at is not None
