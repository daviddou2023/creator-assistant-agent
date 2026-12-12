# Review Gateway Task Contract

本文档固定项目二网关与前端、Worker、Agent core 之间的最小数据契约。
阶段一只定义数据形状和行为约定，不代表所有接口已经实现。

## 1. 任务生命周期

任务整体状态使用 `TaskStatus`：

```text
PENDING -> RUNNING -> SUCCEEDED
                    -> FAILED
```

| 状态 | 含义 |
|---|---|
| `PENDING` | 网关已创建任务，等待 Worker 执行。 |
| `RUNNING` | Worker 已开始执行 Agent。 |
| `SUCCEEDED` | Agent 已完成，结果已保存。 |
| `FAILED` | 任务无法完成，错误信息已保存。 |

`current_step` 表示运行中的业务阶段，不替代 `status`。公开步骤使用稳定的业务名称：

| 步骤 | 含义 | Agent 内部节点映射 |
|---|---|---|
| `planning` | 解析问题并生成任务计划。 | `plan` |
| `data_collection` | 按计划采集指标和评论。 | `execute` |
| `replanning` | 采集失败或数据不足后调整计划。 | `replan` |
| `verification` | 用证据生成解释和可验证假设。 | `verify` |
| `reporting` | 整理最终复盘报告。 | `report` |

`PENDING` 任务的 `current_step` 可以为 `null`；任务进入 `RUNNING` 后应写入当前步骤。
数据不足、评论为空或指标不可用，只要 Agent 正常生成带限制的报告，就应为 `SUCCEEDED`，不应误标为 `FAILED`。

## 2. 接口清单

| 方法和路径 | 作用 | 成功响应 | 约定的状态码 |
|---|---|---|---|
| `POST /api/tasks` | 提交一个新的视频复盘任务。 | `TaskAccepted` | `202` |
| `GET /api/tasks/{task_id}` | 查询任务当前状态、步骤、结果或错误。 | `TaskDetail` | `200` |
| `GET /api/tasks/{task_id}/events` | 通过 SSE 接收任务事件。 | `TaskEvent` 事件流 | `200` |
| `POST /api/tasks/{task_id}/corrections` | 针对已完成报告提交纠偏并创建子任务。 | `CorrectionAccepted` | `202` |
| `POST /api/tasks/{task_id}/confirmation` | 确认报告并沉淀创作经验。 | `ConfirmationAccepted` | `200` |

接口错误约定：

| 状态码 | 含义 |
|---|---|
| `401` | 缺少或无效的身份认证。 |
| `404` | 任务不存在，或任务不属于当前用户。 |
| `409` | 当前任务状态不允许该操作，例如任务尚未完成就纠偏或确认。 |
| `422` | 请求字段不符合 Pydantic 契约。 |

## 3. 请求和响应示例

### 3.1 创建任务

请求：

```json
{
  "video_input": "https://www.bilibili.com/video/BV1HgHP6BEjj",
  "user_question": "为什么点赞率不低，但评论和转发很少？"
}
```

`video_input` 接受 BV 号或带 BV 号的 B 站链接；具体解析规则由网关实现。`user_question` 使用用户的自然语言问题，不要求用户直接指定指标。

响应（`202`）：

```json
{
  "task_id": "4a1e7c0e-9b5c-4f5b-a9cd-5a2f3e0b1f10",
  "status": "PENDING"
}
```

### 3.2 查询任务

执行中：

```json
{
  "task_id": "4a1e7c0e-9b5c-4f5b-a9cd-5a2f3e0b1f10",
  "status": "RUNNING",
  "current_step": "verification",
  "parent_task_id": null,
  "created_at": "2026-12-04T10:00:00Z",
  "updated_at": "2026-12-04T10:00:12Z",
  "started_at": "2026-12-04T10:00:01Z",
  "finished_at": null,
  "result": null,
  "error": null
}
```

成功：

```json
{
  "task_id": "4a1e7c0e-9b5c-4f5b-a9cd-5a2f3e0b1f10",
  "status": "SUCCEEDED",
  "current_step": "reporting",
  "parent_task_id": null,
  "created_at": "2026-12-04T10:00:00Z",
  "updated_at": "2026-12-04T10:00:20Z",
  "started_at": "2026-12-04T10:00:01Z",
  "finished_at": "2026-12-04T10:00:20Z",
  "result": {
    "report": "# 视频复盘\n...",
    "summary": "当前证据支持互动结构存在差异，但不能证明单一因果。",
    "evidence": ["点赞数: 124"],
    "hypotheses": [],
    "data_limitations": ["公开接口不提供完播率。"],
    "comment_counts": {
      "platform_total": 124,
      "fetched": 50,
      "effective": 3
    }
  },
  "error": null
}
```

失败：

```json
{
  "task_id": "4a1e7c0e-9b5c-4f5b-a9cd-5a2f3e0b1f10",
  "status": "FAILED",
  "current_step": "data_collection",
  "parent_task_id": null,
  "created_at": "2026-12-04T10:00:00Z",
  "updated_at": "2026-12-04T10:00:30Z",
  "started_at": "2026-12-04T10:00:01Z",
  "finished_at": "2026-12-04T10:00:30Z",
  "result": null,
  "error": {
    "code": "COLLECTOR_TIMEOUT",
    "message": "视频数据采集超时",
    "retryable": true
  }
}
```

### 3.3 SSE 事件

事件类型使用 `EventType`：`task_accepted`、`step_changed`、`completed`、`failed`。

```text
id: 1740000000000-0
event: step_changed
data: {"event_id":"1740000000000-0","task_id":"4a1e7c0e-9b5c-4f5b-a9cd-5a2f3e0b1f10","type":"step_changed","step":"verification","message":"正在验证解释","occurred_at":"2026-12-04T10:00:12Z"}

```

`event_id` 保留为字符串，以兼容 Redis Stream ID。`step` 可以为 `null`，但 `type` 必须存在。后续实现 Redis Stream 时，使用请求头 `Last-Event-ID` 读取该 ID 之后的事件。

### 3.4 纠偏重跑

请求：

```json
{
  "correction": "这是一个长视频，不能只按短视频的互动节奏解释。"
}
```

响应（`202`）：

```json
{
  "task_id": "7f0db1e7-79ed-46a9-aef3-3d8a5e3a7c21",
  "status": "PENDING"
}
```

新任务的 `parent_task_id` 指向原任务，原任务保持不变。

### 3.5 确认沉淀

请求：

```json
{
  "satisfied": true
}
```

响应（`200`）：

```json
{
  "status": "saved",
  "experience_id": "d7f1f53b-2f6d-4aa8-b2d8-2f9d2c9a5b42"
}
```

只有 `SUCCEEDED` 任务可以确认。重复确认应返回已有的 `experience_id`，不能重复创建经验。

## 4. 模型与数据来源

`review-gateway/app/schemas.py` 是接口模型的单一代码定义：

| 模型 | 作用 |
|---|---|
| `TaskStatus` | 任务整体状态。 |
| `CurrentStep` | 当前业务阶段。 |
| `EventType` | SSE 事件类型。 |
| `CreateTaskRequest` | 创建任务请求。 |
| `TaskAccepted` | 创建任务响应。 |
| `TaskError` | 失败信息。 |
| `TaskResult` | Agent 复盘结果。 |
| `TaskDetail` | 任务完整详情。 |
| `TaskEvent` | 单条实时事件。 |
| `CorrectionRequest` | 用户纠偏请求。 |
| `CorrectionAccepted` | 纠偏子任务响应。 |
| `ConfirmationRequest` | 用户确认请求，必须明确为 `true`。 |
| `ConfirmationAccepted` | 经验沉淀响应。 |

推荐的数据责任边界：

```text
PostgreSQL: TaskStatus、CurrentStep、时间、结果、错误、父子任务关系
Redis Stream: TaskEvent 实时事件和断线续传记录
Agent core: 生成内部状态，由 Worker 映射为 TaskResult 和 TaskEvent
```

Redis 事件不是任务最终事实；客户端刷新或事件丢失后，以 `GET /api/tasks/{task_id}` 的持久化结果为准。

## 5. 阶段一验收标准

阶段一只验收契约，不要求此时已经接通数据库、Redis、Celery 或真实 Agent。

### 5.1 静态检查

1. `schemas.py` 中的模型名称与本文档一致。
2. 请求模型拒绝未定义字段：`CreateTaskRequest`、`CorrectionRequest`、`ConfirmationRequest` 具有 `extra="forbid"`。
3. `video_input` 和 `user_question` 去除首尾空格后仍必须非空。
4. `ConfirmationRequest` 只接受 `satisfied: true`。
5. `TaskEvent.type` 必须是定义的事件枚举，不能为 `null`。

### 5.2 手工模型验证

在网关虚拟环境中打开 Python 解释器，分别验证：

```python
from app.schemas import (
    ConfirmationRequest,
    CreateTaskRequest,
    TaskDetail,
    TaskEvent,
)

CreateTaskRequest(
    video_input="https://www.bilibili.com/video/BV1HgHP6BEjj",
    user_question="为什么点赞率高但评论少？",
)

try:
    CreateTaskRequest(video_input="", user_question="测试")
except Exception as exc:
    print(type(exc).__name__)

try:
    ConfirmationRequest(satisfied=False)
except Exception as exc:
    print(type(exc).__name__)

try:
    TaskEvent(
        event_id="1-0",
        task_id="4a1e7c0e-9b5c-4f5b-a9cd-5a2f3e0b1f10",
        type=None,
        message="测试",
    )
except Exception as exc:
    print(type(exc).__name__)
```

预期：第一个创建请求成功，后面三段分别触发校验错误。

### 5.3 契约场景验收

用文档中的 JSON 逐项核对以下场景：

1. 新任务返回 `PENDING`，有 `task_id`。
2. 执行中返回 `RUNNING`、非空 `current_step`，且 `result` 和 `error` 都为 `null`。
3. 成功任务返回 `SUCCEEDED` 和 `result`，`error` 为 `null`。
4. 失败任务返回 `FAILED` 和 `error`，`result` 为 `null`。
5. 纠偏响应返回新 `task_id`，新任务通过 `parent_task_id` 关联原任务。
6. 确认响应返回固定的 `status="saved"` 和 `experience_id`。
7. SSE 事件都有 `event_id`、`task_id`、`type`、`message`、`occurred_at`；步骤事件包含 `step`。

### 5.4 阶段一通过条件

满足以下条件即可进入阶段二：

- 所有模型都能表达上述五类接口场景。
- 没有用 `str` 表示本应受枚举约束的状态、步骤或事件类型。
- 没有把错误字段混入用户请求模型。
- 没有让任务最终结果只存在于 Redis 事件中。
- 文档示例与 `schemas.py` 字段名称、大小写和可空性一致。


## 幂等提交

以下接口要求携带 UUID 格式的 Idempotency-Key 请求头：

- POST /api/tasks
- POST /api/tasks/{task_id}/corrections

约定：

- 同一用户、相同键、相同请求内容：返回原任务 ID 和当前状态。
- 同一用户、相同键、不同请求内容：返回 409。
- 不同用户使用相同键：互不影响。
- 缺少键或键不是合法 UUID：返回 422。
- 网络重试复用原键；主动发起新分析使用新键。
- 本阶段幂等键不自动过期。

成功受理返回 202，表示任务和待投递记录已保存，
不表示消息已发布或 Agent 已完成。

待投递消息由 scripts.dispatch_outbox 发布。

## 任务进度 SSE

GET /api/tasks/{task_id}/events

### 请求头

- Authorization: Bearer <access_token>，必填。
- Last-Event-ID: <Redis Stream ID>，可选。

### 权限

- 未登录或 Token 失效：401。
- 任务不存在或不属于当前用户：404。

### 事件

- worker_received：Worker 收到任务。
- step_changed：执行阶段变化。
- completed：任务成功，数据库结果已经提交。
- failed：任务失败，数据库错误已经提交。
- task_snapshot：数据库终态快照，不带事件 ID。
- stream_error：进度通道异常，不代表业务任务失败。

### 续传

首次连接回放当前保留的历史事件。
携带 Last-Event-ID 时，只返回该 ID 之后的事件。

历史事件有过期和裁剪限制，不能保证永久回放。
最终状态和报告以 GET /api/tasks/{task_id} 为准。

### 心跳

空闲时发送 SSE 注释行：

: ping

心跳不代表业务进度变化。

### 客户端

浏览器原生 EventSource 不能直接设置 Authorization 请求头。
当前 Bearer Token 方案应使用支持自定义请求头的流式客户端。