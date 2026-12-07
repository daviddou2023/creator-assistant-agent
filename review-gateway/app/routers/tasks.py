import json
from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.dependencies import get_task_store
from app.schemas import (
    ConfirmationAccepted,
    ConfirmationRequest,
    CorrectionAccepted,
    CorrectionRequest,
    CreateTaskRequest,
    EventType,
    TaskAccepted,
    TaskDetail,
    TaskEvent,
    TaskStatus,
)
from app.task_store import MemoryTaskStore
from uuid import UUID, uuid4


router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
)

# 定义查询任务的辅助函数
def get_record_or_404(task_id: UUID, store: MemoryTaskStore):
    record = store.get_task(task_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TASK_NOT_FOUND", "message": "任务不存在"},
        )
    return record

# 创建任务接口
@router.post(
    "",
    response_model=TaskAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_task(
    payload: CreateTaskRequest,
    store: MemoryTaskStore = Depends(get_task_store),
) -> TaskAccepted:
    record = store.create_task(payload)

    return TaskAccepted(
        task_id=record.detail.task_id,
        status=record.detail.status,
    )

# 查询任务接口
@router.get("/{task_id}", response_model=TaskDetail)
def get_task(
    task_id: UUID, 
    store: MemoryTaskStore = Depends(get_task_store),
) -> TaskDetail:
    record = get_record_or_404(task_id, store)
    return record.detail

# 格式化单条SSE事件
def format_sse(event: TaskEvent) -> str:
    payload = event.model_dump(mode="json")

    return (
        f"id: {event.event_id}\n"
        f"event: {event.type.value}\n"
        f"data: {json.dumps(payload, ensure_ascii=False)}\n\n" # 中文原样输出
    )

# 流式返回已有事件
@router.get("/{task_id}/events")
def stream_task_events(
    task_id: UUID,
    store: MemoryTaskStore = Depends(get_task_store),
) -> StreamingResponse:
    record = get_record_or_404(task_id, store)
    def generate() -> Iterator[str]:
        for event in record.events:
            yield format_sse(event) # 遍历 record.events，逐条 yield
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache", # 禁止缓存
            "X-Accel-Buffering": "no", # nginx等代理禁用缓冲
        },
    )

# 纠偏接口
@router.post(
    "/{task_id}/corrections",
    response_model=CorrectionAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_correction_task(
    task_id: UUID,
    payload: CorrectionRequest,
    store: MemoryTaskStore = Depends(get_task_store),
) -> CorrectionAccepted:
    parent = get_record_or_404(task_id, store)

    if parent.detail.status != TaskStatus.SUCCEEDED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TASK_NOT_COMPLETED",
                "message": "只有已完成任务才能提交纠偏",
            },
        )

    child = store.create_correction_task(
        parent=parent,
        correction=payload.correction,
    )

    return CorrectionAccepted(
        task_id=child.detail.task_id,
        status=child.detail.status,
    )

# 沉淀接口
@router.post(
    "/{task_id}/confirmation",
    response_model=ConfirmationAccepted,
)
def confirm_task(
    task_id: UUID,
    payload: ConfirmationRequest,
    store: MemoryTaskStore = Depends(get_task_store),
) -> ConfirmationAccepted:
    record = get_record_or_404(task_id, store)

    if record.detail.status != TaskStatus.SUCCEEDED:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TASK_NOT_COMPLETED",
                "message": "只有已完成任务才能确认沉淀",
            },
        )
    # 第一次生成保存experience_id
    if record.experience_id is None:
        record.experience_id = uuid4()
    # 重复请求直接返回同一个experience_id
    return ConfirmationAccepted(
        experience_id=record.experience_id,
    )