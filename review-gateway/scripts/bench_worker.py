import time
from unittest.mock import patch

from worker.tasks import celery_app


def fake_review(task):
    """模拟Agent执行，固定耗时500毫秒。"""

    time.sleep(0.5)

    # 返回符合TaskResult契约的结果
    return {
        "report": "本地压测报告",
        "summary": "模拟执行 500ms",
        "evidence": [],
        "hypotheses": [],
        "data_limitations": [],
        "comment_counts": {},
    }


if __name__ == "__main__":

    # 仅在当前Worker进程中替换真实Agent
    with patch(
        "worker.tasks.run_agent_review",
        fake_review,
    ):
        celery_app.worker_main([
            "worker",
            "-P",
            "solo",
            "-l",
            "INFO",
        ])