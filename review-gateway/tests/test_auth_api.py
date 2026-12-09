from uuid import uuid4

from app.models import User
from app.security import hash_password


def create_user(db_session, *, username: str, password: str) -> User:
    user = User(
        id=uuid4(),
        username=username,
        password_hash=hash_password(password),
    )
    db_session.add(user)
    db_session.commit() # 落库
    db_session.refresh(user) # 从库读回，拿到DB填充的字段
    return user


# 测试一：成功登录返回 token
def test_login_returns_access_token(api_client, db_session):
    # 造用户
    create_user(
        db_session,
        username="alice",
        password="alice-password",
    )

    response = api_client.post(
        "/api/auth/login",
        json={
            "username": "alice",
            "password": "alice-password",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["access_token"] # 验证有token即可
    assert body["token_type"] == "bearer"


# 测试二：用户存在但是密码错误，返回401
def test_login_with_wrong_password_returns_401(api_client, db_session):
    create_user(
        db_session,
        username="alice",
        password="alice-password",
    )

    response = api_client.post(
        "/api/auth/login",
        json={
            "username": "alice",
            "password": "wrong-password",
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


# 测试三：用户不存在，返回401
def test_login_with_unknown_username_returns_401(api_client):
    response = api_client.post(
        "/api/auth/login",
        json={
            "username": "unknown-user",
            "password": "any-password",
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"