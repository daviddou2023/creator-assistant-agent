
# 测试成功任务首次沉淀
from datetime import datetime, timezone

from app.models import Task, User
from app.schemas import TaskStatus
from app.security import hash_password


def create_user(db_session, username: str) -> User:
    user = User(
        username=username,
        password_hash=hash_password("password"),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def create_succeeded_task(db_session, user: User) -> Task:
    now = datetime.now(timezone.utc)
    task = Task(
        user_id=user.id,
        video_input="https://www.bilibili.com/video/BV123",
        user_question="为什么点赞率不低，但评论很少？",
        status=TaskStatus.SUCCEEDED.value,
        result={
            "report": "测试报告",
            "summary": "测试摘要",
            "evidence": ["点赞率数据"],
            "hypotheses": [{"statement": "互动动机不足", "confidence": "low"}],
            "data_limitations": [],
            "comment_counts": {},
        },
        created_at=now,
        updated_at=now,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


def login_as(api_client, username: str, password: str) -> str:
    response = api_client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


def test_confirm_succeeded_task_creates_experience(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")
    task = create_succeeded_task(db_session, user)

    token = login_as(api_client, "alice", "password")

    response = api_client.post(
        f"/api/tasks/{task.id}/confirmation",
        headers={
            "Authorization": f"Bearer {token}",
        },
        json={
            "satisfied": True,
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "saved"
    assert response.json()["experience_id"] is not None


# 测试重复确认返回同一个ID
def test_repeated_confirmation_returns_same_id(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")
    task = create_succeeded_task(db_session, user)

    token = login_as(api_client, "alice", "password")

    headers = {
        "Authorization": f"Bearer {token}",
    }

    payload = {
        "satisfied": True,
    }

    first = api_client.post(
        f"/api/tasks/{task.id}/confirmation",
        headers=headers,
        json=payload,
    )

    second = api_client.post(
        f"/api/tasks/{task.id}/confirmation",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert (
        first.json()["experience_id"]
        == second.json()["experience_id"]
    )

# 测试未完成任务不能沉淀
def test_pending_task_cannot_be_confirmed(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")

    task = Task(
        user_id=user.id,
        video_input="https://www.bilibili.com/video/BV123",
        user_question="测试问题",
        status=TaskStatus.PENDING.value,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)

    token = login_as(api_client, "alice", "password")

    response = api_client.post(
        f"/api/tasks/{task.id}/confirmation",
        headers={
            "Authorization": f"Bearer {token}",
        },
        json={
            "satisfied": True,
        },
    )

    assert response.status_code == 409

# 测试不满意不能调用确认接口
def test_unsatisfied_confirmation_is_rejected(
    api_client,
    db_session,
):
    user = create_user(db_session, "alice")
    task = create_succeeded_task(db_session, user)
    token = login_as(api_client, "alice", "password")

    response = api_client.post(
        f"/api/tasks/{task.id}/confirmation",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "satisfied": False,
        },
    )

    assert response.status_code == 422
