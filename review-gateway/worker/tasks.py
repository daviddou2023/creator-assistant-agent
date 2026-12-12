from celery.utils.log import get_task_logger

# 导入同一个 celery实例，任务必须绑定到它才能被worker识别
from worker.celery_app import celery_app
from uuid import UUID
from redis.exceptions import RedisError

from app.progress import publish_task_event
from app.schemas import EventType
# celery提供的任务日志器，日志里自动带任务上下文，比裸的logging 更适合 worker
logger = get_task_logger(__name__)


# 注册为celery任务，显式命名
@celery_app.task(name="creator_review.run_task")
def run_review_task(task_id: str) -> None:
    task_uuid = UUID(task_id)
    # 日志确认worker收到消息
    logger.info("Received review task: %s", task_uuid)

    try:
        event_id = publish_task_event(
            task_id=task_uuid,
            event_type=EventType.WORKER_RECEIVED, # 只表示worker收到
            message="Worker 已接收任务，等待接入 Agent 执行",
        )

        logger.info("Published progress event: %s", event_id)

    except RedisError:
        # 进度发布失败不应该让业务执行因此失败，redis挂了不能连累任务
        logger.exception(
            "Failed to publish worker receipt for task %s",
            task_uuid,
        )

    # 后续阶段在这里接入真实 Agent。