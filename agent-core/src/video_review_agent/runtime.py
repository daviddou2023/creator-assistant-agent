"""Framework-independent entry points for running the review agent."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping, Protocol

from video_review_agent.workflow import build_graph


class ProgressSink(Protocol):
    """Receives workflow events without coupling the agent to a transport."""

    def publish(self, event: dict[str, Any]) -> None:
        ...


@dataclass(frozen=True)
class AgentRequest:
    video_id: str
    user_id: str = "default_user"
    user_question: str = "请复盘这条视频的表现"
    platform: str = "bilibili"
    source_path: str = "data/sample_video_metrics.json"
    creator_id: str = "default_creator"
    days_after_publish: int = 7
    max_comments: int = 50
    top_liked_comments_limit: int = 5
    selected_hypotheses: list[dict[str, Any]] | None = None
    user_feedback: str = ""

    def as_state(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("user_id")
        payload["selected_hypotheses"] = self.selected_hypotheses or []
        payload["observations"] = [self.user_feedback] if self.user_feedback else []
        payload["replan_attempts"] = 0
        return payload


def run_agent_task(
    request: AgentRequest | Mapping[str, Any],
    progress_sink: ProgressSink | None = None,
) -> dict[str, Any]:
    """Run the graph and optionally emit node events to an external adapter."""

    sink = progress_sink
    payload = request.as_state() if isinstance(request, AgentRequest) else dict(request)
    payload.pop("user_id", None)
    payload.setdefault("selected_hypotheses", [])
    payload.setdefault("observations", [])
    payload.setdefault("replan_attempts", 0)
    _publish(sink, {"type": "run_started", "video_id": payload.get("video_id", "")})

    state: dict[str, Any] = {}
    for event in build_graph().stream(payload, stream_mode="updates"):
        node, delta = next(iter(event.items()))
        if isinstance(delta, dict):
            state.update(delta)
        _publish(sink, {"type": "node_update", "node": node, "data": delta})

    _publish(sink, {"type": "completed", "result": state})
    return state


def _publish(sink: ProgressSink | None, event: dict[str, Any]) -> None:
    if sink is not None:
        sink.publish(event)
