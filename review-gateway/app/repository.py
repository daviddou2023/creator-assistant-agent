from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Experience, Task, TaskOutbox
from app.submission import IdempotencyConflictError
from app.schemas import (
    ConfirmationAccepted,
    CreateTaskRequest,
    CurrentStep,
    TaskDetail,
    TaskError,
    TaskResult,
    TaskStatus,
)
from app.schemas import AgentTaskInput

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

    # 确认经验沉淀
    def confirm_experience(
            self, 
            task: Task
    ) -> ConfirmationAccepted:
        if task.status != TaskStatus.SUCCEEDED.value:
            raise ValueError("只有成功完成的任务才能沉淀经验")

        if task.result is None:
            raise ValueError(
                "成功任务缺少分析结果，无法沉淀经验"
            )

        existing = self.get_experience_by_task(task.id)
        # 重复确认直接返回已有 experience_id
        if existing is not None:
            return ConfirmationAccepted(experience_id=existing.id)
        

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
            # return ConfirmationAccepted(experience_id=experience.id)
        except IntegrityError:
            # 并发确认时，另一个请求可能先插入了同一 task_id
            self.db.rollback()
            # 如果经验已经存在（之前确认过），直接返回它的 ID，不进入插入逻辑
            """
            existing = self.db.scalar(
                select(Experience).where(Experience.task_id == task.id)
            )
            """
            existing = self.get_experience_by_task(task.id)
            if existing is not None:
                return ConfirmationAccepted(experience_id=existing.id)
            raise
        """
        except Exception:
            self.db.rollback()
            raise
        """
        return ConfirmationAccepted(
            experience_id=experience.id,
        )

    # 按照幂等键查询
    def get_task_by_idempotency_key(
            self,
            *,
            user_id: UUID,
            idempotency_key: str,
    ) -> Task | None:
        return self.db.scalar(
            select(Task).where(
                # 和 Task的复合约束保持一致：(user_id, idempotency_key)
                Task.user_id == user_id,
                Task.idempotency_key == idempotency_key,
            )
        )

    # 内容一致性检验
    def check_request_fingerprint(
            self,
            task: Task,
            fingerprint: str,
    ) -> Task:
        # 指纹相同返回已有任务，指纹不同抛异常
        if task.request_fingerprint != fingerprint:
            raise IdempotencyConflictError(
                "同一个 Idempotency-Key 不能用于不同的请求内容"
            )
        return task

    # 核心提交方法，将可防止重复提交和可靠投递整合到一起
    def submit_task(
            self,
            *,
            user_id: UUID,
            idempotency_key: str,
            fingerprint: str, # 由make_fingerprint算好
            video_input: str,
            user_question: str,
            parent_task_id: UUID | None = None,
    ) -> Task:
        # 快速处理已经提交过的请求:大多数重复提交在这里命中
        existing = self.get_task_by_idempotency_key(
            user_id=user_id,
            idempotency_key=idempotency_key,
        )

        if existing is not None:
            return self.check_request_fingerprint(
                existing,
                fingerprint,
            )

        now = datetime.now(timezone.utc)
        # 构造新任务，写入幂等键和指纹，方便后续比对
        task = Task(
            user_id=user_id,
            parent_task_id=parent_task_id,
            video_input=video_input,
            user_question=user_question,
            idempotency_key=idempotency_key,
            request_fingerprint=fingerprint,
            status=TaskStatus.PENDING.value,
            current_step=None,
            created_at=now,
            updated_at=now,
        )

        # outbox实现
        try:
            # 把任务加入对话
            self.db.add(task)
            # 把 INSERT 发给DB，拿到 task.id，但是事务未提交
            self.db.flush()
            # 写待投递记录（published_at默认None)
            self.db.add(
                TaskOutbox(
                    task_id=task.id,
                    created_at=now,
                )
            )

            # 任务与outbox待投递记录一起提交
            self.db.commit()
            # 读回DB默认值
            self.db.refresh(task)

            return task
        # 兜底处理并发竞态
        except IntegrityError:
            self.db.rollback()

            # 重查existing，此时A已经提交，B能查到A插入的任务，B进入except
            existing = self.get_task_by_idempotency_key(
                user_id=user_id,
                idempotency_key=idempotency_key,
            )

            # 冲突不是来自幂等，而是其他约束
            if existing is None:
                raise

            # AB是相同内容的重复提交，返回existing；同键但是内容不同，抛IdempotencyConflictError，上层转409
            return self.check_request_fingerprint(
                existing,
                fingerprint,
            )
        except Exception:
            self.db.rollback()
            raise

    def to_agent_input(self, task: Task) -> AgentTaskInput:
        return AgentTaskInput(
            task_id=task.id,
            video_input=task.video_input,
            user_question=task.user_question,
            parent_task_id=task.parent_task_id,

        )

    # 按 task_id 查经验
    def get_experience_by_task(
        self,
        task_id: UUID,
    ) -> Experience | None:
        return self.db.scalar(
            select(Experience).where(
                Experience.task_id == task_id
            )
        )




        
    





