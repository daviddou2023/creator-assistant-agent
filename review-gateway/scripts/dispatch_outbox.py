from datetime import datetime, timezone

from sqlalchemy import select

from app.database import SessionLocal
from app.models import TaskOutbox
from worker.celery_app import celery_app

# 投递一条
def dispatch_one() -> bool:
    with SessionLocal() as db:
        with db.begin():
            outbox = db.scalar(
                select(TaskOutbox)
                .where(TaskOutbox.published_at.is_(None)) # 跳过已发布的，只取未发布的
                .order_by(TaskOutbox.created_at, TaskOutbox.id) # 先创建的先发
                .with_for_update(skip_locked=True) # 行级锁，跳过已经被锁的行
                .limit(1) # 一次只取一条
            )

            # 队列空了，没有待投递的了
            if outbox is None:
                return False

            # 发消息到celery
            celery_app.send_task(
                "creator_review.run_task", # 任务名
                args=[str(outbox.task_id)],
                task_id=str(outbox.task_id),
                retry=False, # celery不重试
            )
            # send_task 成功 -> 设置 published_at -> 退出 with -> commit
            outbox.published_at = datetime.now(timezone.utc)

        # 离开 db.begin() 后才表示数据库提交成功。
        return True


def main() -> None:
    count = 0

    # 每次运行最多处理 100 条，避免一次调用无限执行。
    for _ in range(100):
        if not dispatch_one():
            break

        count += 1

    print(f"本次成功发布 {count} 条任务消息")


if __name__ == "__main__":
    main()