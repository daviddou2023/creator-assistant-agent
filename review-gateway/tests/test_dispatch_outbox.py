from unittest.mock import patch
from uuid import uuid4

import pytest

from app.models import TaskOutbox, User
from app.repository import SqlTaskRepository
from scripts.dispatch_outbox import dispatch_one


def test_dispatch_recovers_after_broker_error(db_session):
    """消息投递失败后，Outbox 应保留记录并支持重新投递。"""

    # 1. 创建测试用户
    user = User(
        username="dispatch-test",
        password_hash="unused",
    )

    db_session.add(user)
    db_session.flush()

    # 2. 创建任务，同时生成Outbox记录
    repository = SqlTaskRepository(db_session)

    task = repository.submit_task(
        user_id=user.id,
        idempotency_key=str(uuid4()),
        fingerprint="sample",
        video_input="BV1HgHP6BEjj",
        user_question="评论为什么少？",
    )

    # 3. 查询Outbox记录
    row = (
        db_session.query(TaskOutbox)
        .filter_by(task_id=task.id)
        .one()
    )

    # 4. 模拟Celery发送消息
    with patch(
        "scripts.dispatch_outbox.celery_app.send_task"
    ) as send:

        # 模拟消息发送失败
        send.side_effect = ConnectionError(
            "broker unavailable"
        )

        # dispatch_one应该抛出异常
        with pytest.raises(ConnectionError):
            dispatch_one()

        # 重新读取数据库中的状态
        db_session.refresh(row)

        # 投递失败，不能标记为已经发布
        assert row.published_at is None

        # 5. 模拟消息服务恢复
        send.reset_mock(side_effect=True)

        # 再次投递
        assert dispatch_one() is True

        db_session.refresh(row)

        # 投递成功后应该记录发布时间
        assert row.published_at is not None

        # 6. 再次执行，不应该重复投递
        assert dispatch_one() is False

        # 校验发送消息的参数
        send.assert_called_once_with(
            "creator_review.run_task",
            args=[str(task.id)],
            task_id=str(task.id),
            retry=False,
        )