from enum import Enum
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field
from datetime import datetime, timezone
from typing import Literal
from typing import Any

# 定义任务的整体状态
class TaskStatus(str, Enum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"

# 描述用户提交新视频复盘任务时需要提供的数据
class CreateTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    video_input: str = Field(min_length=1, max_length=500)
    user_question: str = Field(min_length=1, max_length=2000)

# 描述网关接收新任务后返回的任务ID和初始状态
class TaskAccepted(BaseModel):
    task_id: UUID
    status: TaskStatus = TaskStatus.PENDING

# 描述任务失败时返回的错误代码、错误信息和是否可以重试
class TaskError(BaseModel):
    code: str
    message: str
    retryable: bool

# 定义SSE实时事件的类型
class EventType(str, Enum):
    TASK_ACCEPTED = "task_accepted" # API已创建任务、写库
    WORKER_RECEIVED = "worker_received" # Worker进程收到了这条消息
    STEP_CHANGED = "step_changed"  # 执行推进到某一步
    COMPLETED = "completed" # 任务成功完成
    FAILED = "failed" # 任务失败


# 定义任务当前执行到哪个业务阶段
class CurrentStep(str, Enum):
    PLANNING = "planning"
    DATA_COLLECTION = "data_collection"
    REPLANNING = "replanning"
    VERIFICATION = "verification"
    REPORTING = "reporting"

# 描述agent成功后完成复盘后生成的报告、证据、假设和数据限制
class TaskResult(BaseModel):
    report: str
    summary: str
    evidence: list[str]
    hypotheses: list[dict[str, Any]]
    data_limitations: list[str]
    comment_counts: dict[str, Any]

# 描述某个任务的完整当前状态，包括进度、结果和错误结果
class TaskDetail(BaseModel):
    task_id: UUID
    status: TaskStatus
    current_step: CurrentStep | None = None
    parent_task_id: UUID | None = None
    created_at: datetime 
    updated_at: datetime 
    started_at: datetime | None = None
    finished_at: datetime | None = None
    result: TaskResult | None = None
    error: TaskError | None = None 


# 描述通过SSE推送给前端的一条任务进度事件
class TaskEvent(BaseModel):
    event_id: str
    task_id: UUID
    type: EventType 
    step: CurrentStep | None = None
    message: str
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

# 描述用户针对已有报告提交的纠偏意见
class CorrectionRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
    )

    correction: str = Field(min_length=1, max_length=2000)

# 描述网关成功接收纠偏并创建新任务后的响应
class CorrectionAccepted(BaseModel):
    task_id: UUID
    status: TaskStatus


# 描述用户确认复盘报告是否准确的请求
class ConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    satisfied: Literal[True]

# 描述系统成功将用户认可的报告沉淀为经验后的响应
class ConfirmationAccepted(BaseModel):
    status: Literal["saved"] = "saved"
    experience_id: UUID

class LoginRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid", # 禁止出现多余字段，减少客户端攻击面
        str_strip_whitespace=False, # 不去掉字符串首尾空格
    )

    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=1024)

class TokenResponse(BaseModel):
    access_token: str # 访问令牌，后续请求放在 Authorizaation: Bearer <token> 头中
    token_type: Literal["bearer"] = "bearer"


# 把数据库中的任务转换成agent所需的输入
class AgentTaskInput(BaseModel):
    task_id: UUID
    video_input: str
    user_question: str
    parent_task_id: UUID | None = None