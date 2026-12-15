from unittest.mock import patch

from app.models import Task
from app.schemas import TaskStatus
from worker.tasks import run_review_task


def test_worker_passes_correction_to_agent(
    db_session,
    succeeded_parent_and_child,
):
    child = succeeded_parent_and_child

    fake_result = {
        "report": "重跑后的报告",
        "summary": "重跑摘要",
        "evidence": ["新的证据"],
        "hypotheses": [],
        "data_limitations": [],
        "comment_counts": {},
    }

    with patch(
        "worker.tasks.run_agent_review",
        return_value=fake_result,
    ) as mocked_agent:
        run_review_task(str(child.id))

    mocked_agent.assert_called_once()

    agent_input = mocked_agent.call_args.args[0]

    assert agent_input.task_id == child.id
    assert agent_input.parent_task_id == child.parent_task_id
    assert "用户纠偏" in agent_input.user_question

    db_session.expire_all()

    updated = db_session.get(Task, child.id)

    assert updated.status == TaskStatus.SUCCEEDED.value
    assert updated.result["report"] == "重跑后的报告"