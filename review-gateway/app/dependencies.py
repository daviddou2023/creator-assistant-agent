"""from app.task_store import MemoryTaskStore

# 下划线表示模块私有，外部不直接import，而是通过下面函数获取
_task_store = MemoryTaskStore()

def get_task_store() -> MemoryTaskStore:
    return _task_store # 直接返回全局实例
"""

from app.task_store import MemoryTaskStore

# 下划线表示模块私有，外部不直接import，而是通过下面函数获取
_task_store = MemoryTaskStore()

def get_task_store() -> MemoryTaskStore:
    return _task_store # 直接返回全局实例

from collections.abc import Generator

from fastapi import Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.repository import SqlTaskRepository


def get_task_repository(
        db: Session = Depends(get_db), # get_db 拿到Session，再把它传给get_task_repository
) -> Generator[SqlTaskRepository, None, None]:
    # yield 将依赖的生命周期拉长到覆盖整个请求，请求前后分别做setup/teardown
    yield SqlTaskRepository(db) # 每次请求执行一次


from uuid import UUID

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.database import get_db, SessionLocal
from app.models import User
from app.repository import SqlTaskRepository
from app.schemas import TaskDetail
from app.security import decode_access_token

# FastAPI 提供的安全方案，从请求头中提取 token
bearer = HTTPBearer(auto_error=False) # Bearer<token> 中没带token返回 401

def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> User:
    unauthorized = HTTPException(
        status_code=401,
        detail="未登录或登录已失效",
        headers={"WWW-Authenticate": "Bearer"},
    )

    # 请求没带 Authorization: Bearer 头，credentials为None
    if credentials is None:
        raise unauthorized

    try:
        # 从 token中解析出 user_id
        user_id = decode_access_token(credentials.credentials)
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise unauthorized

    # 不能只信token，还要查库确认用户存在
    user = db.get(User, user_id)
    if user is None:
        raise unauthorized

    return user # 合法token + 数据库真实存在的用户 双重确认的可信身份

def get_sse_task(
    task_id: UUID,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer), # 复用全局bearer
) -> TaskDetail:
    """在开始长连接前完成认证和归属查询，并关闭数据库 Session。"""
    # 短生命周期
    with SessionLocal() as db:
        # 复用已有 JWT 校验和用户查询逻辑。
        current_user = get_current_user(
            credentials=credentials,
            db=db,
        )

        # 归属查询
        repository = SqlTaskRepository(db)
        task = repository.get_owned_task(task_id, current_user.id)

        if task is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "code": "TASK_NOT_FOUND",
                    "message": "任务不存在",
                },
            )

        return repository.to_task_detail(task) # 返回已经转换好的 TaskDetail而非ORM