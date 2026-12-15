import json
# from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status, Header
from fastapi.responses import StreamingResponse

from app.dependencies import get_task_repository
# from app.dependencies import get_task_store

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
# from app.task_store import MemoryTaskStore
from app.models import Task
from uuid import UUID, uuid4


from app.dependencies import get_current_user # 认证依赖，返回可信 User 对象
from app.models import User # 用于路由参数类型标注

from app.submission import IdempotencyConflictError, make_fingerprint
import asyncio
import logging
import re

from fastapi import Request
from redis.asyncio import Redis as AsyncRedis # 异步 redis
from redis.exceptions import RedisError
from starlette.concurrency import run_in_threadpool # 同步函数丢线程池

from app.database import SessionLocal
from app.dependencies import get_sse_task
from app.progress import (
    get_progress_redis_url, # 读 stream
    parse_task_event, # 解析事件
    task_stream_key, # 构造 key
)
from app.schemas import EventType




router = APIRouter(
    prefix="/tasks",
    tags=["tasks"],
)

logger = logging.getLogger(__name__)

STREAM_ID_PATTERN = re.compile(r"^\d+-\d+$")

TERMINAL_STATUSES = {
    TaskStatus.SUCCEEDED,
    TaskStatus.FAILED,
}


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


"""
# 保留阶段二的函数（旧的SSE专用函数）
def get_record_or_404(task_id: UUID, store: MemoryTaskStore):
    record = store.get_task(task_id)
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TASK_NOT_FOUND", "message": "任务不存在"},
        )
    return record
"""

# 终态辅助查询
def read_task_snapshot(task_id: UUID) -> TaskDetail | None:
    """调用前必须已经完成任务归属校验。"""
    with SessionLocal() as db:
        repository = SqlTaskRepository(db)
        task = repository.get_task(task_id)

        if task is None:
            return None

        return repository.to_task_detail(task)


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


"""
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
"""

# 新的真正的基于 redis stream的sse接口
@router.get("/{task_id}/events")
async def stream_task_events(
    task_id: UUID, 
    request: Request, # 用于 is_disconnected() 检测断开
    # 浏览器重连自动带，续传游标
    last_event_id: str | None = Header(
        default=None,
        alias="Last-Event-ID",
    ),
    # 流前认证+归属校验+快照
    initial_task: TaskDetail = Depends(get_sse_task), # get_sse_task 抛401/404
) -> StreamingResponse:

    # 校验 Last-Event-ID 格式
    if (
        last_event_id is not None
        and STREAM_ID_PATTERN.fullmatch(last_event_id) is None # Redis Stream ID 格式
    ):
        raise HTTPException(
            status_code=400,
            detail={
                "code": "INVALID_EVENT_ID",
                "message": "Last-Event-ID 格式不正确",
            },
        )

    # 首次连接从头回放；重连则读取指定 ID 之后的事件。
    cursor = last_event_id or "0-0"

    # 创建异步客户端
    client = AsyncRedis.from_url(
        get_progress_redis_url(),
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=10,
    )

    # 在响应头发出之前检查 Redis，失败时才能返回 HTTP 503。
    try:
        await client.ping()
    except RedisError as exc:
        await client.aclose()

        # 进度服务不可用（Redis挂了），但是任务本身可能还在执行
        raise HTTPException(
            status_code=503,
            detail={
                "code": "PROGRESS_UNAVAILABLE",
                "message": "进度服务暂时不可用，请通过任务查询接口查看状态",
            },
        ) from exc

    async def generate():
        nonlocal cursor

        try:
            while True:
                # 客户端断开 -> 退出生成器（停止读redis、释放资源）
                if await request.is_disconnected():
                    return

                # 读 redis stream
                batches = await client.xread(
                    streams={task_stream_key(task_id): cursor}, # 从 cursor之后读
                    count=100, # 最多100条
                    block=5000, # 异步阻塞
                )

                if batches:
                    for _, entries in batches:
                        for event_id, fields in entries:
                            event = parse_task_event(event_id, fields)
                            cursor = event_id # 更新游标

                            yield format_sse(event) # 逐条解析，yield给客户端

                            if event.type in {
                                EventType.COMPLETED,
                                EventType.FAILED,
                            }:
                                return

                    continue

                # 兜底逻辑：不能只靠redis判断任务结束
                # 没有新事件时检查数据库终态。
                # 同步数据库查询放入线程池，避免阻塞异步事件循环。
            
                snapshot = await run_in_threadpool( # 丢到线程池，防止异步生成器里直接调用阻塞事件循环
                    read_task_snapshot, # 同步 DB 查询
                    task_id,
                )

                # 任务被删
                if snapshot is None:
                    return

                if snapshot.status in TERMINAL_STATUSES:
                    # 这是状态快照，不是 Redis 中的可续传事件，所以没有 id。
                    data = json.dumps(
                        snapshot.model_dump(mode="json"),
                        ensure_ascii=False,
                    )

                    yield (
                        "event: task_snapshot\n"
                        f"data: {data}\n\n"
                    )
                    return

                # SSE 注释行：保持连接，不代表业务进度发生变化。
                yield ": ping\n\n"

        # 客户端断开时候 starlette可能取消任务
        except asyncio.CancelledError:
            raise

        except RedisError:
            logger.exception(
                "Redis progress stream failed for task %s",
                task_id,
            )

            # 此时 HTTP 200 响应头已经发送，不能再改成 HTTP 503。
            # 也不能发送业务 failed，任务本身可能仍然正常执行。
            yield (
                "event: stream_error\n"
                'data: {"code":"PROGRESS_UNAVAILABLE",'
                '"message":"进度连接中断，请重新连接或查询任务状态"}\n\n'
            )

        finally:
            await client.aclose() # 无论怎么退出，关闭 redis客户端

    return StreamingResponse( # 标准 SSE 响应头
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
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
        task_id=task_id, 
        user_id=current_user.id, 
        repository=repository,
    ) 

    if parent.status != TaskStatus.SUCCEEDED.value:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "TASK_NOT_COMPLETED",
                "message": "只有已完成任务才能提交纠偏",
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
            status_code=422,
            detail={
                "code": "CORRECTION_CONTEXT_TOO_LONG",
                "message": "原问题与纠偏意见合并后不能超过 2000 字符",
            },
        )
    fingerprint = make_fingerprint(
            operation="correct_task", # 命名空间和创建任务区分开
            payload={
                "parent_task_id": str(parent.id), # 同一个纠偏内容针对不同父任务，是不同的请求
                "correction": payload.correction,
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
            status_code=409, # 同一个幂等键不同内容，返回409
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
    task = get_task_or_404(
        task_id=task_id, 
        user_id=current_user.id, 
        repository=repository,
        )

    if task.status != TaskStatus.SUCCEEDED.value:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "TASK_NOT_COMPLETED",
                "message": "只有成功任务才能沉淀经验",
            },
        )

    if task.result is None:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "RESULT_NOT_AVAILABLE",
                "message": "任务缺少分析结果，无法沉淀经验",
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
    # return repository.confirm_experience(task)
    try:
        return repository.confirm_experience(task)

    except ValueError as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "EXPERIENCE_NOT_READY",
                "message": str(exc),
            },
        ) from exc