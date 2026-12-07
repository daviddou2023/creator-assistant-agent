from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import UUID, uuid4
from app.schemas import (
    CreateTaskRequest,
    CurrentStep,
    EventType,
    TaskDetail,
    TaskEvent,
    TaskStatus,
)

# 一条任务的完整记录：任务详情 + 原始请求 + 事件列表 + 可选关联
@dataclass
class TaskRecord:
    detail: TaskDetail # 任务详情
    request: CreateTaskRequest # 原始请求参数
    events: list[TaskEvent] = field(default_factory=list) # 事件流
    experience_id: UUID | None = None # 关联的经验ID


class MemoryTaskStore:
    def __init__(self) -> None:
        self._tasks: dict[UUID, TaskRecord] = {} # 字典存储：{task_id: TaskRecord}
    # 创建任务
    def create_task(self, payload: CreateTaskRequest, parent_task_id: UUID | None = None) -> TaskRecord:
        task_id = uuid4() # 生成UUID
        now = datetime.now(timezone.utc) # 当前 UTC 时间

        detail = TaskDetail(
            task_id=task_id, 
            status=TaskStatus.PENDING,
            current_step=None,
            parent_task_id=parent_task_id, # 支持子任务关联父任务
            created_at=now,
            updated_at=now,
        )

        accepted_event = TaskEvent(
            event_id=f"{int(now.timestamp() * 1000)}-0",
            task_id=task_id,
            type=EventType.TASK_ACCEPTED,
            message="任务已创建，等待执行",
        )

        record = TaskRecord(
            detail=detail,
            request=payload,
            events=[accepted_event]
        )
        self._tasks[task_id] = record # 存入字典
        return record

    # 查询任务
    def get_task(self, task_id: UUID) -> TaskRecord | None:
        return self._tasks.get(task_id)

    # 创建纠偏子任务，把用户纠偏追加到原问题后面
    def create_correction_task(self, parent: TaskRecord, correction: str) -> TaskRecord:
        new_payload = CreateTaskRequest(
            video_input=parent.request.video_input,
            user_question=(
                f"{parent.request.user_question}\n"
                f"用户纠偏: {correction}"
            ),
        )
        return self.create_task(
            payload=new_payload,
            parent_task_id=parent.detail.task_id,
        )
        