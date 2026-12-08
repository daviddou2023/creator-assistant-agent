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