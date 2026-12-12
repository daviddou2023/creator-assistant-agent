import json
import os
from datetime import datetime, timezone
from uuid import UUID

from redis import Redis

from app.schemas import CurrentStep, EventType, TaskEvent


STREAM_TTL_SECONDS = 24 * 60 * 60
STREAM_MAX_LENGTH = 1000 # 每个stream最多1000条

# 独立的redis地址
def get_progress_redis_url() -> str:
    return os.environ["PROGRESS_REDIS_URL"]

# 每个任务一条 stream
def task_stream_key(task_id: UUID | str) -> str:
    return f"creator:task:{task_id}:events"

# 写入事件
def publish_task_event(
    task_id: UUID | str,
    event_type: EventType,
    message: str,
    step: CurrentStep | None = None,
) -> str:
    """写入事件，返回 Redis 自动生成的 Stream ID。"""
    payload = {
        "task_id": str(task_id),
        "type": event_type.value, # 事件类型
        "step": step.value if step is not None else None,
        "message": message, # 人类可读消息
        "occurred_at": datetime.now(timezone.utc).isoformat(),
    }

    # 连接 redis：短超时
    with Redis.from_url(
        get_progress_redis_url(),
        decode_responses=True, # 读回字符串
        socket_connect_timeout=3,
        socket_timeout=3,
    ) as client:
        # pipeline 默认使用事务，让写入和设置过期时间一起执行，把 XAAD和EXPIRE打包一次发送
        with client.pipeline() as pipeline:
            # 向 stream中追加一条事件
            pipeline.xadd(
                task_stream_key(task_id),
                {"payload": json.dumps(payload, ensure_ascii=False)}, # 整个事件作为一个JSON字符串存在 payload字段
                maxlen=STREAM_MAX_LENGTH,
                approximate=True,
            )
            pipeline.expire(
                task_stream_key(task_id),
                STREAM_TTL_SECONDS,
            )

            results = pipeline.execute()

    return results[0] # XADD返回自动生成的 Stream ID


# 把 Stream 记录转换成 TaskEvent
def parse_task_event(
    event_id: str, # 从 XREAD拿到
    fields: dict[str, str],
) -> TaskEvent:
    payload = json.loads(fields["payload"])
    payload["event_id"] = event_id # 把 Redis 的 Stream ID 作为 event_id

    return TaskEvent.model_validate(payload)