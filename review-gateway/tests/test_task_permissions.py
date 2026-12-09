from datetime import datetime, timezone
from uuid import uuid4

from app.models import Task, User
from app.security import hash_password

# 共享常量
PASSWORD = "test-password"
VIDEO_INPUT = "https://www.bilibili.com/video/BV1HgHP6BEjj"
USER_QUESTION = "为什么点赞率不低，但评论和转发很少？"


def create_user(db_session, *, username: str) -> User:
    user = User(
        id=uuid4(),
        username=username,
        password_hash=hash_password(PASSWORD),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


# 登录拿token
def login(api_client, *, username: str) -> str:
    response = api_client.post(
        "/api/auth/login",
        json={
            "username": username,
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200
    return response.json()["access_token"]


# 构造认证头
def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}

# 造一个已完成任务，测试纠偏和沉淀接口
def create_succeeded_task(db_session, *, user_id) -> Task:
    now = datetime.now(timezone.utc)
    task = Task(
        id=uuid4(),
        user_id=user_id,
        video_input=VIDEO_INPUT,
        user_question=USER_QUESTION,
        status="SUCCEEDED", # 指定已完成
        current_step="reporting",
        result={
            "report": "复盘报告",
            "summary": "点赞率较高，但评论和转发较少。",
            "evidence": ["点赞数据来自视频公开页面"],
            "hypotheses": [
                {
                    "statement": "后续可测试更明确的评论引导。",
                    "scope": "相近主题的视频",
                    "confidence": "low",
                    "validation": "对比下一条相近视频的评论表现",
                }
            ],
            "data_limitations": [],
            "comment_counts": {},
        },
        error=None,
        created_at=now,
        updated_at=now,
        started_at=now,
        finished_at=now,
    )
    db_session.add(task)
    db_session.commit()
    db_session.refresh(task)
    return task


def test_task_endpoints_reject_missing_token(api_client):
    response = api_client.post(
        "/api/tasks",
        json={
            "video_input": VIDEO_INPUT,
            "user_question": USER_QUESTION,
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_task_endpoints_reject_invalid_token(api_client):
    response = api_client.post(
        "/api/tasks",
        headers=auth_headers("not-a-valid-token"),
        json={
            "video_input": VIDEO_INPUT,
            "user_question": USER_QUESTION,
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_owner_can_read_own_task(api_client, db_session):
    alice = create_user(db_session, username="alice")
    task = create_succeeded_task(db_session, user_id=alice.id)
    alice_token = login(api_client, username="alice")

    response = api_client.get(
        f"/api/tasks/{task.id}",
        headers=auth_headers(alice_token),
    )

    assert response.status_code == 200
    assert response.json()["task_id"] == str(task.id)


def test_other_user_cannot_read_task(api_client, db_session):
    alice = create_user(db_session, username="alice")
    create_user(db_session, username="bob")
    task = create_succeeded_task(db_session, user_id=alice.id)
    bob_token = login(api_client, username="bob")

    response = api_client.get(
        f"/api/tasks/{task.id}",
        headers=auth_headers(bob_token),
    )

    assert response.status_code == 404


def test_other_user_cannot_submit_correction(api_client, db_session):
    alice = create_user(db_session, username="alice")
    create_user(db_session, username="bob")
    task = create_succeeded_task(db_session, user_id=alice.id)
    bob_token = login(api_client, username="bob")

    response = api_client.post(
        f"/api/tasks/{task.id}/corrections",
        headers=auth_headers(bob_token),
        json={"correction": "请考虑这是一条长视频"},
    )

    assert response.status_code == 404


def test_other_user_cannot_confirm_task(api_client, db_session):
    alice = create_user(db_session, username="alice")
    create_user(db_session, username="bob")
    task = create_succeeded_task(db_session, user_id=alice.id)
    bob_token = login(api_client, username="bob")

    response = api_client.post(
        f"/api/tasks/{task.id}/confirmation",
        headers=auth_headers(bob_token),
        json={"satisfied": True},
    )

    assert response.status_code == 404