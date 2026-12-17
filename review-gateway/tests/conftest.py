import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import delete, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session


GATEWAY_ROOT = Path(__file__).resolve().parents[1]
if str(GATEWAY_ROOT) not in sys.path:
    sys.path.insert(0, str(GATEWAY_ROOT))

AGENT_CORE_SOURCE = GATEWAY_ROOT.parent / "agent-core" / "src"
if str(AGENT_CORE_SOURCE) not in sys.path:
    sys.path.insert(0, str(AGENT_CORE_SOURCE))

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError(
        "请设置 TEST_DATABASE_URL，并确保它指向专用测试数据库。"
    )

# 防止测试代码误删开发数据库中的数据
if make_url(TEST_DATABASE_URL).database != "creator_review_test":
    raise RuntimeError(
        "pytest 只能连接专用库 creator_review_test"
    )


# database.py 在模块导入时读取 DATABASE_URL，
# 所以要在导入 app.database 之前设置。
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["JWT_SECRET"] = "test-only-secret-for-review-gateway"
# Worker 模块只需 broker URL 才能初始化 Celery；这些测试不会投递到真实队列。
os.environ["CELERY_BROKER_URL"] = "redis://localhost:6379/15"

from app.database import Base  # noqa: E402
from app.models import Experience, Task, User, TaskOutbox  # noqa: E402



@pytest.fixture(scope="session")
def test_engine():
    engine = create_engine(TEST_DATABASE_URL)

    # 创建测试用表结构。模型已经通过上面的导入注册到 Base.metadata。
    Base.metadata.create_all(engine)

    yield engine

    # 只对 TEST_DATABASE_URL 指向的专用测试数据库执行。
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def db_session(test_engine):
    with Session(test_engine, expire_on_commit=False) as db:
        try:
            yield db
        finally:
            db.rollback()

    # 每个测试后清理本次测试产生的行。
    # 先删引用 experiences 的记录，再删 tasks。
    with Session(test_engine) as cleanup_db:
        cleanup_db.execute(delete(TaskOutbox)) #  outbox引用了任务表，所以必须先删除outbox
        cleanup_db.execute(delete(Experience))
        cleanup_db.execute(delete(Task))
        cleanup_db.execute(delete(User))
        cleanup_db.commit()


# 让API请求使用专门测试数据库，跑完再还原
@pytest.fixture
def api_client(test_engine):
    from fastapi.testclient import TestClient

    from app.database import get_db
    from app.main import app

    def override_get_db():
        with Session(test_engine, expire_on_commit=False) as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db

    with TestClient(app) as client:
        yield client

    app.dependency_overrides.clear()
