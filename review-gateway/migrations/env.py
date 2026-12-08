import os
# from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.database import Base
from app import models  # noqa: F401，导入模型以注册表结构


config = context.config

"""
if config.config_file_name is not None:
    fileConfig(config.config_file_name)
"""

database_url = os.getenv("DATABASE_URL")
if not database_url:
    raise RuntimeError("运行 Alembic 前必须设置 DATABASE_URL")

# Alembic 配置使用 % 插值，先转义 URL 中可能出现的百分号
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))

# 告诉alembic以这份 metadata作为代码侧的结构基准
target_metadata = Base.metadata

# 离线模式：不连数据库
def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True, # autogenerate时检测列类型变化
    )

    with context.begin_transaction():
        context.run_migrations()

# 在线模式：真正连数据库执行迁移
def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool, # 避免连接池挂着不关导致占用连接
    )

    with connectable.connect() as connection:
        context.configure( # 绑定链接与metadata
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()