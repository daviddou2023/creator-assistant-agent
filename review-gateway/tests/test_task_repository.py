from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models import Experience, Task, User
from app.repository import SqlTaskRepository
from app.security import hash_password
from app.schemas import (
    CreateTaskRequest,
    CurrentStep,
    TaskError,
    TaskResult,
    TaskStatus,
)


def make_request() -> CreateTaskRequest:
    return CreateTaskRequest(
        video_input="https://www.bilibili.com/video/BV1HgHP6BEjj",
        user_question="为什么点赞率高，但评论和转发很少？",
    )


def make_result() -> dict:
    return {
        "report": "# 视频复盘\n当前证据不能证明单一因果。",
        "summary": "点赞较多，但评论样本有限。",
        "evidence": ["点赞数: 124"],
        "hypotheses": [
            {
                "statement": "后续同类型视频可以测试更明确的评论引导。",
                "scope": "同一创作者、相近主题",
                "confidence": "low",
                "validation": "比较下一条相近视频的评论数",
            }
        ],
        "data_limitations": ["公开接口不提供完播率。"],
        "comment_counts": {
            "platform_total": 124,
            "fetched": 50,
            "effective": 3,
        },
    }


def make_error() -> dict:
    return {
        "code": "COLLECTOR_TIMEOUT",
        "message": "视频数据采集超时",
        "retryable": True,
    }


def make_task(
    repository: SqlTaskRepository,
    *,
    status: TaskStatus,
    result: dict | None = None,
    error: dict | None = None,
) -> Task:
    """创建测试用户及其任务，并设置测试需要的任务状态。"""

    # 先创建真实存在的用户，满足 tasks.user_id 的外键约束。
    user = User(
        username=f"test_{uuid4().hex}",
        password_hash=hash_password("test-password"),
    )
    repository.db.add(user)
    repository.db.commit()
    repository.db.refresh(user)

    # 创建任务时明确指定任务归属。
    task = repository.create_task(
        make_request(),
        user_id=user.id,
    )

    task.status = status.value
    task.current_step = CurrentStep.VERIFICATION.value
    task.result = result
    task.error = error
    task.updated_at = datetime.now(timezone.utc)

    repository.db.commit()
    repository.db.refresh(task)

    return task


# 查询不存在的UUID返回 None
def test_get_unknown_uuid_returns_none(db_session):
    repository = SqlTaskRepository(db_session)

    task = repository.get_task(uuid4())

    assert task is None


# 纠偏子任务关联父任务
def test_correction_task_references_parent(db_session):
    repository = SqlTaskRepository(db_session)
    parent = make_task(
        repository,
        status=TaskStatus.SUCCEEDED,
        result=make_result(),
    )

    child = repository.create_correction_task(
        parent=parent,
        correction="这是长视频，请考虑视频时长对观看行为的影响。",
    )

    assert child.id != parent.id
    assert child.parent_task_id == parent.id
    assert child.status == TaskStatus.PENDING.value
    assert child.video_input == parent.video_input
    assert "用户纠偏" in child.user_question
    assert "这是长视频" in child.user_question


# PostgreSQL JSONB 读回后，可以由仓储转换为 TaskResult 和 TaskError
def test_result_and_error_json_convert_to_task_detail(db_session):
    repository = SqlTaskRepository(db_session)

    succeeded_task = make_task(
        repository,
        status=TaskStatus.SUCCEEDED,
        result=make_result(),
    )
    failed_task = make_task(
        repository,
        status=TaskStatus.FAILED,
        error=make_error(),
    )

    # expire_all 确保后续转换读取的是数据库保存后的数据。
    db_session.expire_all()

    succeeded_detail = repository.to_task_detail(
        repository.get_task(succeeded_task.id)
    )
    failed_detail = repository.to_task_detail(
        repository.get_task(failed_task.id)
    )

    assert isinstance(succeeded_detail.result, TaskResult)
    assert succeeded_detail.result.summary == make_result()["summary"]
    assert succeeded_detail.result.comment_counts["effective"] == 3
    assert succeeded_detail.error is None
    assert succeeded_detail.current_step == CurrentStep.VERIFICATION

    assert failed_detail.result is None
    assert isinstance(failed_detail.error, TaskError)
    assert failed_detail.error.code == "COLLECTOR_TIMEOUT"
    assert failed_detail.error.retryable is True


# 非成功任务不能沉淀经验
def test_non_succeeded_task_cannot_be_confirmed(db_session):
    repository = SqlTaskRepository(db_session)
    pending_task = make_task(
        repository,
        status=TaskStatus.PENDING,
    )

    with pytest.raises(ValueError, match="只有成功完成的任务"):
        repository.confirm_experience(pending_task)


# 首次确认创建经验并保存报告摘要、证据和假设
def test_first_confirmation_creates_experience(db_session):
    repository = SqlTaskRepository(db_session)
    task = make_task(
        repository,
        status=TaskStatus.SUCCEEDED,
        result=make_result(),
    )

    response = repository.confirm_experience(task)

    assert response.status == "saved"
    assert response.experience_id is not None

    saved = db_session.scalar(
        select(Experience).where(Experience.task_id == task.id)
    )
    assert saved is not None
    assert saved.id == response.experience_id
    assert saved.summary == make_result()["summary"]
    assert saved.evidence == make_result()["evidence"]
    assert saved.hypotheses == make_result()["hypotheses"]


# 重复确认返回同一个经验 ID
def test_repeated_confirmation_returns_same_experience_id(db_session):
    repository = SqlTaskRepository(db_session)
    task = make_task(
        repository,
        status=TaskStatus.SUCCEEDED,
        result=make_result(),
    )

    first = repository.confirm_experience(task)
    second = repository.confirm_experience(task)

    assert first.experience_id == second.experience_id

# 重复确认后，同一任务在数据库中最多有一条经验
def test_database_allows_at_most_one_experience_per_task(db_session):
    repository = SqlTaskRepository(db_session)
    task = make_task(
        repository,
        status=TaskStatus.SUCCEEDED,
        result=make_result(),
    )

    repository.confirm_experience(task)
    repository.confirm_experience(task)

    count = db_session.scalar(
        select(func.count())
        .select_from(Experience)
        .where(Experience.task_id == task.id)
    )

    assert count == 1