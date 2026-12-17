from uuid import uuid4

from app.models import User, Task, TaskOutbox
from app.security import hash_password
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier



PASSWORD = "test-password"
VIDEO_INPUT = "https://www.bilibili.com/video/BV1HgHP6BEjj"
USER_QUESTION = "为什么点赞率不低，但评论和转发很少？"


def create_user(db_session, *, username: str) -> User:
    """在测试数据库中创建一个用户。"""
    user = User(
        username=username,
        password_hash=hash_password(PASSWORD),
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def login(api_client, *, username: str) -> str:
    """调用登录接口并返回访问 Token。"""
    response = api_client.post(
        "/api/auth/login",
        json={
            "username": username,
            "password": PASSWORD,
        },
    )

    assert response.status_code == 200
    return response.json()["access_token"]


def make_headers(*, token: str, idempotency_key: str) -> dict[str, str]:
    """构造带认证信息和幂等键的请求头。"""
    return {
        "Authorization": f"Bearer {token}",
        "Idempotency-Key": idempotency_key,
    }


def make_payload(
    *,
    user_question: str = USER_QUESTION,
) -> dict[str, str]:
    """构造创建任务的请求体。"""
    return {
        "video_input": VIDEO_INPUT,
        "user_question": user_question,
    }


def test_repeated_submission_with_same_key_returns_same_task(
    api_client,
    db_session,
):
    """相同用户用相同键和相同内容重试，只返回同一个任务。"""
    user = create_user(db_session, username=f"alice_{uuid4().hex}")
    token = login(api_client, username=user.username)
    idempotency_key = str(uuid4())
    headers = make_headers(
        token=token,
        idempotency_key=idempotency_key,
    )
    payload = make_payload()

    first = api_client.post(
        "/api/tasks",
        headers=headers,
        json=payload,
    )
    second = api_client.post(
        "/api/tasks",
        headers=headers,
        json=payload,
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["task_id"] == second.json()["task_id"]


def test_reusing_same_key_with_different_payload_returns_409(
    api_client,
    db_session,
):
    """相同用户把同一个键用于不同内容时，接口返回冲突。"""
    user = create_user(db_session, username=f"alice_{uuid4().hex}")
    token = login(api_client, username=user.username)
    headers = make_headers(
        token=token,
        idempotency_key=str(uuid4()),
    )

    first = api_client.post(
        "/api/tasks",
        headers=headers,
        json=make_payload(),
    )
    second = api_client.post(
        "/api/tasks",
        headers=headers,
        json=make_payload(
            user_question="为什么播放量高，但点赞率很低？",
        ),
    )

    assert first.status_code == 202
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_different_keys_create_different_tasks(
    api_client,
    db_session,
):
    """相同用户使用不同键提交相同内容，会创建两个任务。"""
    user = create_user(db_session, username=f"alice_{uuid4().hex}")
    token = login(api_client, username=user.username)
    payload = make_payload()

    first = api_client.post(
        "/api/tasks",
        headers=make_headers(
            token=token,
            idempotency_key=str(uuid4()),
        ),
        json=payload,
    )
    second = api_client.post(
        "/api/tasks",
        headers=make_headers(
            token=token,
            idempotency_key=str(uuid4()),
        ),
        json=payload,
    )

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["task_id"] != second.json()["task_id"]


def test_missing_idempotency_key_returns_422(
    api_client,
    db_session,
):
    """没有提供幂等键时，请求参数校验失败。"""
    user = create_user(db_session, username=f"alice_{uuid4().hex}")
    token = login(api_client, username=user.username)

    response = api_client.post(
        "/api/tasks",
        headers={
            "Authorization": f"Bearer {token}",
        },
        json=make_payload(),
    )

    assert response.status_code == 422

# 测试并发场景
def test_concurrent_retry_creates_one_outbox(
    api_client,
    db_session,
):
    """并发重复提交只创建一个任务和一条 Outbox。"""

    # 创建测试用户
    user = create_user(
        db_session,
        username=f"race_{uuid4().hex}",
    )

    # 用户登录
    token = login(
        api_client,
        username=user.username,
    )

    # 两个请求使用相同的幂等键
    headers = make_headers(
        token=token,
        idempotency_key=str(uuid4()),
    )

    # 等待两个线程都准备完成一起发送请求
    gate = Barrier(2)

    def submit():
        gate.wait(timeout=5)

        response = api_client.post(
            "/api/tasks",
            headers=headers,
            json=make_payload(),
        )

        assert response.status_code == 202, response.text

        return response.json()["task_id"]

    # 创建两个线程，并发提交任务
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(submit)
            for _ in range(2)
        ]

        ids = [
            future.result()
            for future in futures
        ]

    # 数据库中只能有一个任务
    task = (
        db_session.query(Task)
        .filter_by(user_id=user.id)
        .one()
    )

    # 两次请求返回的任务ID必须一致
    assert ids == [str(task.id)] * 2

    # 数据库中只能有一条对应的Outbox记录
    row = (
        db_session.query(TaskOutbox)
        .filter_by(task_id=task.id)
        .one() # 查血结果必须恰好为一条，否则抛出异常
    )

    # 尚未执行Dispatcher
    assert row.published_at is None