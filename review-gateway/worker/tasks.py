from celery.utils.log import get_task_logger

# 导入同一个 celery实例，任务必须绑定到它才能被worker识别
from worker.celery_app import celery_app

# celery提供的任务日志器，日志里自动带任务上下文，比裸的logging 更适合 worker
logger = get_task_logger(__name__)


# 注册为celery任务，显式命名
@celery_app.task(name="creator_review.run_task")
def run_review_task(task_id: str) -> None:
    logger.info(
        "Received review task: %s",
        task_id,
    )