import json
from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status, Header
from fastapi.responses import StreamingResponse

from app.dependencies import get_task_repository
from app.dependencies import get_task_store

from app.schemas import (
    ConfirmationAccepted,
    ConfirmationRequest,
    CorrectionAccepted,
    CorrectionRequest,
    CreateTaskRequest,
    TaskAccepted,
    TaskEvent,
    TaskDetail,
    TaskStatus,
)
from app.repository import SqlTaskRepository
from app.task_store import MemoryTaskStore
from app.models import Task
from uuid import UUID, uuid4


from app.dependencies import get_current_user # 认证依赖，返回可信 User 对象
from app.models import User # 用于路由参数类型标注

from app.submission import IdempotencyConflictError, make_fingerprint

router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
)

# 定义查询任务的辅助函数
# 带 user_id 的查询，被所以单任务接口复用（详情、纠偏、确认、SSE）
def get_task_or_404(
    task_id: UUID, 
    user_id: UUID,
    repository: SqlTaskRepository,
) -> Task:
    # 不存在和不属于当前用户都返回 None
    task = repository.get_owned_task(task_id, user_id) # 带归属的查询

    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TASK_NOT_FOUND", "message": "任务不存在"},
        )
    return task

# 保留阶段二的函数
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
    idempotency_key: UUID = Header(..., alias="Idempotency-Key"), # 任务提交必须带幂等键头
    current_user: User = Depends(get_current_user),
    repository: SqlTaskRepository = Depends(get_task_repository),
) -> TaskAccepted:
    fingerprint = make_fingerprint(
        operation="create_task", # 采用命名空间与纠偏任务区分开
        payload=payload.model_dump(mode="json"),
    )

    try:
        # 创建任务不用传 parent_task_id
        task = repository.submit_task(
            user_id=current_user.id,
            idempotency_key=str(idempotency_key),
            fingerprint=fingerprint,
            video_input=payload.video_input,
            user_question=payload.user_question,
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": str(exc),
            },
        ) from exc # 保留异常链

    return TaskAccepted(
        task_id=task.id,
        status=TaskStatus(task.status), # 返回真实状态，因为幂等命中的任务状态不确定
    )

# 查询任务接口
@router.get("/{task_id}", response_model=TaskDetail)
def get_task(
    task_id: UUID, 
    current_user: User = Depends(get_current_user),
    repository: SqlTaskRepository = Depends(get_task_repository),
) -> TaskDetail:
    task = get_task_or_404(
        task_id, 
        current_user.id, 
        repository,
    )
    return repository.to_task_detail(task)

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
    idempotency_key: UUID = Header(..., alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    repository: SqlTaskRepository = Depends(get_task_repository),
) -> CorrectionAccepted:
    # 先校验父任务归属，避免通过幂等查询绕过权限检查
    parent = get_task_or_404(
        task_id, 
        current_user.id, 
        repository,
    ) 

    if parent.status != TaskStatus.SUCCEEDED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TASK_NOT_COMPLETED",
                "message": "只有已完成任务才能提交纠偏",
            },
        )

    fingerprint = make_fingerprint(
        operation="correct_task", # 命名空间和创建任务区分开
        payload={
            "parent_task_id": str(parent.id), # 同一个纠偏内容针对不同父任务，是不同的请求
            "correction": payload.correction,
        },
    )
    """
    child = repository.create_correction_task(
        parent=parent,
        correction=payload.correction,
    )
    """
    # 拼接子任务问题
    child_question = (
        f"{parent.user_question}\n"
        f"用户纠偏：{payload.correction}"
    )

    # 不能超过数据库 user_question 字段的上限
    if len(child_question) > 2000:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={
                "code": "CORRECTION_CONTEXT_TOO_LONG",
                "message": "原问题与纠偏意见合并后不能超过 2000 字符",
            },
        )

    try:
        child = repository.submit_task(
            user_id=current_user.id,
            idempotency_key=str(idempotency_key),
            fingerprint=fingerprint,
            video_input=parent.video_input,
            user_question=child_question,
            parent_task_id=parent.id,
        )
    except IdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, # 同一个幂等键不同内容，返回409
            detail={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": str(exc),
            },
        ) from exc

    return CorrectionAccepted(
        task_id=child.id,
        status=TaskStatus(child.status),
    )

# 沉淀接口
@router.post(
    "/{task_id}/confirmation",
    response_model=ConfirmationAccepted,
)
def confirm_task(
    task_id: UUID,
    payload: ConfirmationRequest,
    current_user: User = Depends(get_current_user),
    repository: SqlTaskRepository = Depends(get_task_repository),
) -> ConfirmationAccepted:
    task = get_task_or_404(task_id, current_user.id, repository)

    if task.status != TaskStatus.SUCCEEDED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "TASK_NOT_COMPLETED",
                "message": "只有已完成任务才能确认沉淀",
            },
        )
    """
    # 第一次生成保存experience_id
    if record.experience_id is None:
        record.experience_id = uuid4()
    # 重复请求直接返回同一个experience_id
    return ConfirmationAccepted(
        experience_id=record.experience_id,
    )
    """
    return repository.confirm_experience(task)