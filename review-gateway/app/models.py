from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, JSON, String, UniqueConstraint
# 任务强绑定
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base

# Task表：主表
class Task(Base):
    __tablename__ = "tasks"

    # 同一个用户不能创建两条具有相同幂等键的任务
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "idempotency_key",
            name="uq_tasks_user_id_idempotency_key",
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    user_id: Mapped[UUID] = mapped_column(
    PG_UUID(as_uuid=True),
    ForeignKey("users.id"), # 每个任务归属一个用户，删除/查询时候受外键约束
    nullable=False, # 每个任务必须有归属用户
    index=True,
    )

    idempotency_key: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    request_fingerprint: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )

    parent_task_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tasks.id"), # 自引用外键，指向本表的id
        nullable=True,
    )

    video_input: Mapped[str] = mapped_column(String(500), nullable=False)
    user_question: Mapped[str] = mapped_column(String(2000), nullable=False)

    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        index=True,
    )
    current_step: Mapped[str | None] = mapped_column(
        String(40),
        nullable=True,
    )

    # JSONB 存任意结构的结果/错误，以二进制存储，写入稍慢但是读取快、支持索引（GIN）、会去重key
    result: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    error: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    username: Mapped[str] = mapped_column(
        String(80),
        unique=True,
        nullable=False,
    )
    password_hash: Mapped[str] = mapped_column(
        String,
        nullable=False,
    )


# experience表：经验沉淀表
class Experience(Base):
    __tablename__ = "experiences"
    __table_args__ = (
        # 强制要求一个任务最多一条经验记录
        UniqueConstraint("task_id", name="uq_experiences_task_id"),
    )

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )
    task_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tasks.id"),
        nullable=False,
    )
    summary: Mapped[str] = mapped_column(String, nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    hypotheses: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

# 新建事务性发件箱
class TaskOutbox(Base):
    __tablename__ = "task_outbox"

    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid4,
    )

    task_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tasks.id"),
        nullable=False,
        unique=True, # 一个任务一条outbox记录
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )


