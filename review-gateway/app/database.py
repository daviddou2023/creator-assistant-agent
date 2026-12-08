import os
from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

DATABASE_URL = os.environ["DATABASE_URL"]

if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL 未设置。请设置 PostgreSQL 连接地址后再启动网关"
    )

# 创建同步引擎
engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True, # 每次从池里取连接前先ping一下，失效的自动丢弃重建
)

# 创建 Session 工厂
SessionLocal = sessionmaker(
    bind=engine, # 绑定到上面创建的引擎
    class_=Session,
    expire_on_commit=False, # commit后对象属性不过期，可继续访问
)

# 声明式基类,所有 ORM 模型继承它，Base.metadata 收集所有表定义
class Base(DeclarativeBase):
    pass

# 路由里 db: Session = Depends(get_db)注入同步会话。
def get_db() -> Generator[Session, None, None]: # yield出去的是 Session，send 和 return 都是 None
    # async wiath AsyncSessionLocal() as session:
        # yield session
    db = SessionLocal() # 开对话
    try:
        yield db # 交给路由使用
    finally:
        db.close() # 关闭会话