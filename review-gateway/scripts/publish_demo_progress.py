import argparse
from uuid import UUID

from app.progress import publish_task_event
from app.schemas import CurrentStep, EventType


def main() -> None:
    parser = argparse.ArgumentParser(
        description="向指定任务发布一条演示进度，不修改数据库状态",
    )

    parser.add_argument("task_id", type=UUID)

    parser.add_argument(
        "--step",
        required=True,
        choices=[step.value for step in CurrentStep],
    )

    parser.add_argument(
        "--message",
        default="演示进度事件",
    )

    args = parser.parse_args()

    # 发布事件
    event_id = publish_task_event( # 写 redis stream，返回 stream ID
        task_id=args.task_id,
        event_type=EventType.STEP_CHANGED, # 固定任务类型是步骤变化
        step=CurrentStep(args.step),
        message=args.message,
    )

    # 方便用户确认发布成功，拿这个ID去对照SSE输出
    print(f"Published event: {event_id}")


if __name__ == "__main__":
    main()