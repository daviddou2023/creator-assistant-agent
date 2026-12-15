from celery.utils.log import get_task_logger
from datetime import datetime, timezone
# 导入同一个 celery实例，任务必须绑定到它才能被worker识别
from worker.celery_app import celery_app
from uuid import UUID
from redis.exceptions import RedisError

from app.database import SessionLocal
from app.models import Task
from app.progress import publish_task_event
from app.repository import SqlTaskRepository
from app.schemas import (
    CurrentStep,
    EventType,
    TaskError,
    TaskStatus,
)
from app.agent_runner import run_agent_review
# celery提供的任务日志器，日志里自动带任务上下文，比裸的logging 更适合 worker
logger = get_task_logger(__name__)



"""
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
"""
# 注册为celery任务，显式命名
@celery_app.task(
    name="creator_review.run_task",
)
def run_review_task(task_id: str) -> None:
    task_uuid = UUID(task_id)

    with SessionLocal() as db:
        repository = SqlTaskRepository(db)
        task = repository.get_task(task_uuid) # 不带user_id，worker是可信内部进程，不需要校验

        if task is None:
            logger.error("Task not found: %s", task_uuid)
            return

        # 终态就幂等跳过
        if task.status in {
            TaskStatus.SUCCEEDED.value,
            TaskStatus.FAILED.value,
        }:
            logger.info(
                "Task already finished, skip rerun: %s",
                task_uuid,
            )
            return

        now = datetime.now(timezone.utc)

        task.status = TaskStatus.RUNNING.value
        task.started_at = task.started_at or now
        task.updated_at = now
        task.current_step = CurrentStep.PLANNING.value

        # 先提交DB
        db.commit()

        try:
            # 再发布事件
            publish_task_event(
                task_id=task_uuid,
                event_type=EventType.STEP_CHANGED,
                step=CurrentStep.PLANNING,
                message="开始重新分析",
            )
        except RedisError:
            logger.exception(
                "Failed to publish planning event: %s",
                task_uuid,
            )

        # 转为agent输入
        agent_input = repository.to_agent_input(task)

    try:
        # 真正调用agent
        result = run_agent_review(agent_input)

    except Exception as exc: # 任何agent失败都转 FAILED
        logger.exception(
            "Agent execution failed: %s",
            task_uuid,
        )

        # agent执行期间会话已经关闭了，失败处理要重新开新对话
        with SessionLocal() as db:
            failed_task = db.get(Task, task_uuid)

            if failed_task is None:
                return

            now = datetime.now(timezone.utc)

            failed_task.status = TaskStatus.FAILED.value
            failed_task.error = TaskError(
                code="AGENT_EXECUTION_FAILED",
                message=str(exc),
                retryable=False,
            ).model_dump()

            failed_task.updated_at = now
            failed_task.finished_at = now

            db.commit()

        try:
            publish_task_event(
                task_id=task_uuid,
                event_type=EventType.FAILED,
                message="Agent 分析失败",
            )
        except RedisError:
            logger.exception(
                "Failed to publish failed event: %s",
                task_uuid,
            )

        return

    # agent成功处理的会话
    with SessionLocal() as db:
        succeeded_task = db.get(Task, task_uuid)

        if succeeded_task is None:
            return

        now = datetime.now(timezone.utc)

        succeeded_task.status = TaskStatus.SUCCEEDED.value
        succeeded_task.current_step = CurrentStep.REPORTING.value
        succeeded_task.result = result
        succeeded_task.error = None
        succeeded_task.updated_at = now
        succeeded_task.finished_at = now

        db.commit()

    try:
        publish_task_event(
            task_id=task_uuid,
            event_type=EventType.COMPLETED,
            step=CurrentStep.REPORTING,
            message="分析报告已生成",
        )
    except RedisError:
        logger.exception(
            "Failed to publish completed event: %s",
            task_uuid,
        )