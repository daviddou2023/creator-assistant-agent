# Creator Assistant Platform

面向短视频创作者的证据驱动复盘系统。仓库按职责拆成两个独立 Python 子项目：Agent 核心引擎和后端网关；`integration/` 保存跨项目工作流评估与后续联调配置。

## 项目结构

- `agent-core/`：LangGraph 工作流、数据采集与分析、经验检索、离线评测。对外提供纯 Python `run_agent_task` 入口，不依赖 Flask、FastAPI、Celery 或 Redis。
- `review-gateway/`：FastAPI 服务和 Celery Worker 骨架。当前旧 Flask Dashboard 保留在 `review-gateway/app/service_runtime.py`，用于迁移期间兼容。
- `integration/`：采集失败重规划、用户纠偏重跑等跨项目工作流评估；后续放 Docker Compose 和压测脚本。
- `knowledges/`：项目架构和产品决策记录。

## 安装

在仓库根目录执行：

```powershell
python -m pip install -e .\agent-core
python -m pip install -e .\review-gateway
```

## 启动

旧 Dashboard 兼容入口：

```powershell
python server.py
```

FastAPI 网关骨架：

```powershell
uvicorn app.main:app --app-dir .\review-gateway --reload
```

CLI 示例：

```powershell
python .\agent-core\demo.py --platform json --video-id demo-video-001
```

使用真实 B 站数据时，设置 `.env` 中的 `DEEPSEEK_API_KEY`，并将 `--platform` 设为 `bilibili`。

## 评测

Agent 单轮评测：

```powershell
python .\agent-core\eval\run_eval.py --mode both --output .\agent-core\eval\runs\latest.json
```

跨项目工作流评估：

```powershell
python .\integration\workflow_eval\run_workflow_eval.py --output .\integration\workflow_eval\runs\latest.json
```

评测案例和固定 fixtures 位于 `agent-core/eval/`。请保留 `cases.jsonl` 中现有人工标注；运行 `build_dataset.py --force` 会覆盖标注草稿。

## 当前迁移状态

Agent 核心和网关已有独立包配置。FastAPI 目前只提供健康检查，Celery Worker 可调用 Agent 核心；JWT、任务数据库、幂等提交、Redis Stream 和 SSE 网关流程仍待实现。旧 Flask Dashboard 暂时仍使用进程内任务和 SSE。

公开 B 站数据不包含创作者后台的 5 秒跳出率、平均播放时长、完播率或真实留存曲线。单条视频的累计数据也不能证明因果关系；报告会将这些限制作为结论边界。

LLM 配置与项目说明见 [项目知识库](knowledges/00_README.md)。
