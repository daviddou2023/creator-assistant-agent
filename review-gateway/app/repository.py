from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Experience, Task
from app.schemas import (
    ConfirmationAccepted,
    CreateTaskRequest,
    CurrentStep,
    TaskDetail,
    TaskError,
    TaskResult,
    TaskStatus,
)

class SqlTaskRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    # 创建任务（含事务处理）
    def create_task(
            self,
            payload: CreateTaskRequest,
            *, # *之后的参数必须用关键字传
            user_id: UUID, # 强制必填
            parent_task_id: UUID | None = None,
    ) -> Task: # 返回 Task，再交给 to_task_detail
        now = datetime.now(timezone.utc)

        # 构建 ORM 对象
        task = Task(
            user_id=user_id, # 把归属写入 ORM 对象
            parent_task_id=parent_task_id,
            video_input=payload.video_input,
            user_question=payload.user_question,
            status=TaskStatus.PENDING.value,
            current_step=None,
            created_at=now,
            updated_at=now,
        )

        try:
            self.db.add(task) # 加入对话
            self.db.commit()  # 写入库
            self.db.refresh(task) # 从库读回
            return task
        except Exception:
            self.db.rollback()
            raise

    # 查询任务
    def get_task(self, task_id: UUID) -> Task | None:
        return self.db.get(Task, task_id)

    # 新增按照归属查询：
    def get_owned_task(
            self,
            task_id: UUID,
            user_id: UUID,
    ) -> Task | None:
        return self.db.scalar(
            select(Task).where(
                Task.id == task_id, # 存在
                Task.user_id == user_id, # 归属
            )
        )

    # 创建纠偏子任务
    def create_correction_task(
            self,
            parent: Task, # 是 ORM Task 对象
            correction: str,
    ) -> Task:
        payload = CreateTaskRequest(
            video_input=parent.video_input,
            user_question=(
                f"{parent.user_question}\n"
                f"用户纠偏: {correction}"
            ),
        )

        return self.create_task(
            payload=payload,
            user_id=parent.user_id,
            parent_task_id=parent.id,
        )

    # ORM到 pydantic的转换
    def to_task_detail(self, task: Task) -> TaskDetail:
        result = (
            TaskResult.model_validate(task.result) # task.result 是 JSONB 字典，用 pydantic校验并转成 TaskResult模型
            if task.result is not None
            else None
        )
        error = (
            TaskError.model_validate(task.error)
            if task.error is not None
            else None
        )
        current_step = (
            CurrentStep(task.current_step)
            if task.current_step is not None
            else None
        )

        return TaskDetail(
            task_id=task.id,
            status=TaskStatus(task.status),
            current_step=current_step,
            parent_task_id=task.parent_task_id,
            created_at=task.created_at,
            updated_at=task.updated_at,
            started_at=task.started_at,
            finished_at=task.finished_at,
            result=result,
            error=error,
        )

    # 确认沉淀
    def confirm_experience(self, task: Task) -> ConfirmationAccepted:
        if task.status != TaskStatus.SUCCEEDED.value:
            raise ValueError("只有成功完成的任务才能沉淀经验")

        existing = self.db.scalar(
            select(Experience).where(Experience.task_id == task.id)
        )
        # 重复确认直接返回已有 experience_id
        if existing is not None:
            return ConfirmationAccepted(experience_id=existing.id)
        if task.result is None:
            raise ValueError("成功任务缺少分析结果，无法沉淀经验")

        now = datetime.now(timezone.utc)
        # 从 task.result 中提取字段填入 Experience
        experience = Experience(
            task_id=task.id,
            summary=task.result.get("summary", ""),
            evidence=task.result.get("evidence", []),
            hypotheses=task.result.get("hypotheses", []),
            created_at=now,
        )

        try:
            self.db.add(experience)
            self.db.commit()
            self.db.refresh(experience)
            return ConfirmationAccepted(experience_id=experience.id)
        except IntegrityError:
            # 并发确认时，另一个请求可能先插入了同一 task_id
            self.db.rollback()
            # 如果经验已经存在（之前确认过），直接返回它的 ID，不进入插入逻辑
            existing = self.db.scalar(
                select(Experience).where(Experience.task_id == task.id)
            )
            if existing is not None:
                return ConfirmationAccepted(experience_id=existing.id)
            raise
        except Exception:
            self.db.rollback()
            raise


