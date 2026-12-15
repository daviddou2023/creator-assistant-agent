import re
from typing import Any

from video_review_agent.runtime import AgentRequest, run_agent_task

from app.schemas import AgentTaskInput, TaskResult


_BV_PATTERN = re.compile(r"BV[0-9A-Za-z]{10}(?![0-9A-Za-z])")
_CORRECTION_PREFIX = "\n用户纠偏："


def run_agent_review(task: AgentTaskInput) -> dict[str, Any]:
    """运行真实复盘 Agent，并返回符合网关 TaskResult 契约的结果。"""
    match = _BV_PATTERN.search(task.video_input)
    if match is None:
        raise ValueError("video_input 中没有有效的 BV 号")

    question = task.user_question
    feedback = ""

    # 当前纠偏接口将纠偏意见追加到原问题末尾。
    # 拆开后分别传给 Agent 的 user_question 和 user_feedback。
    if task.parent_task_id is not None:
        original_question, separator, correction = question.rpartition(
            _CORRECTION_PREFIX
        )
        if separator:
            question = original_question
            feedback = correction

    request = AgentRequest(
        video_id=match.group(0),
        user_question=question,
        user_feedback=feedback,
        platform="bilibili",
    )

    state = run_agent_task(request)

    # 在 Worker 写入 PostgreSQL 前校验结果。
    # 校验失败会抛出异常，由 Worker 的失败处理逻辑接管。
    result = TaskResult.model_validate(
        {
            "report": state.get("report"),
            "summary": state.get("summary"),
            "evidence": state.get("evidence"),
            "hypotheses": state.get("hypotheses"),
            "data_limitations": state.get("data_limitations"),
            "comment_counts": state.get("comment_counts"),
        }
    )

    return result.model_dump(mode="json")