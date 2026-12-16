from datetime import datetime, timezone
from uuid import uuid4

from app.models import Task, TaskOutbox, User
from app.schemas import TaskStatus
from app.security import hash_password


def login_as(api_client, username: str, password: str) -> str:
    response = api_client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def create_user(db_session, username: str) -> User:
    user = User(
        username=username,
        password_hash=hash_password("password"),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user

# 造已完成的任务（SUCCEEDED）
def create_succeeded_task(db_session, user: User) -> Task:
    task = Task(
        user_id=user.id,
        video_input="https://www.bilibili.com/video/BV123",
        user_question="为什么点赞率不低，但评论很少？",
        status=TaskStatus.SUCCEEDED.value,
        result={
            "report": "测试报告",
            "summary": "测试摘要",
            "evidence": ["点赞率数据"],
            "hypotheses": [
                {
                    "statement": "互动动机不足",
                    "confidence": 0.8,
                }
            ],
            "data_limitations": [],
            "comment_counts": {},
        },
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task

# 测试纠偏创建子任务
def test_correction_creates_child_task(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")
    parent = create_succeeded_task(db_session, user)

    token = login_as(api_client, "alice", "password")

    response = api_client.post(
        f"/api/tasks/{parent.id}/corrections",
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid4()), # 新的幂等键
        },
        json={
            "correction": "这是一条长视频，请考虑视频时长。",
        },
    )

    assert response.status_code == 202

    child_id = response.json()["task_id"]
    child = db_session.get(Task, child_id) # 从 DB查子任务

    assert child is not None
    assert child.parent_task_id == parent.id
    assert "用户纠偏：这是一条长视频" in child.user_question # 拼接内容

    outbox = db_session.query(TaskOutbox).filter_by(task_id=child.id).one()
    assert outbox.published_at is None

# 测试父任务未成功
def test_correction_requires_succeeded_parent(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")

    task = Task(
        user_id=user.id,
        video_input="https://www.bilibili.com/video/BV123",
        user_question="测试问题",
        status=TaskStatus.RUNNING.value, # 设定父任务状态是 RUNNING
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    token = login_as(api_client, "alice", "password")

    response = api_client.post(
        f"/api/tasks/{task.id}/corrections",
        headers={
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": str(uuid4()),
        },
        json={
            "correction": "请重新分析",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "TASK_NOT_COMPLETED"

# 测试纠偏幂等，重复纠偏返回同一个子任务
def test_repeated_correction_returns_same_child(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")
    parent = create_succeeded_task(db_session, user)
    token = login_as(api_client, "alice", "password")

    key = str(uuid4())

    headers = {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": key,
    }

    payload = {
        "correction": "请结合视频时长重新分析",
    }

    first = api_client.post(
        f"/api/tasks/{parent.id}/corrections",
        headers=headers,
        json=payload,
    )

    # 设置同一个幂等键且同一个内容
    second = api_client.post(
        f"/api/tasks/{parent.id}/corrections",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["task_id"] == second.json()["task_id"]


def test_correction_idempotency_key_rejects_different_content(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")
    parent = create_succeeded_task(db_session, user)
    token = login_as(api_client, "alice", "password")
    key = str(uuid4())
    headers = {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": key,
    }

    first = api_client.post(
        f"/api/tasks/{parent.id}/corrections",
        headers=headers,
        json={"correction": "请考虑视频时长"},
    )
    second = api_client.post(
        f"/api/tasks/{parent.id}/corrections",
        headers=headers,
        json={"correction": "请考虑评论样本数量"},
    )

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"
