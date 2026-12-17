# 阶段八 ｜ 测试、联调和性能验证

沿用阶段七的 FastAPI、PostgreSQL、Outbox、Celery 和 Redis Streams。下面是自己动手实现的参考，代码块没有安装进项目。先用一次真实任务证明业务能走通，再用固定耗时的 Agent 替身测本机调度能力。两组数据分开报告。

## 1. 先确定要交付什么

```text
review-gateway/
  tests/
    conftest.py                 修改，防止清空开发库
    test_task_submission.py     修改，追加并发幂等测试
    test_dispatch_outbox.py     新增，覆盖投递失败、恢复和跳过
  scripts/
    bench_worker.py             新增，只给本地性能实验用
integration/
  scripts/
    smoke_review.py             新增，真实父任务 → 纠偏 → 确认
  loadtest/
    run_load.py                 新增，采集每条任务的指标
    README.md                   修改，替换占位文字，记录环境与结果
```

第一版不需要改 app、worker、迁移或 API 返回结构。已有 tests 覆盖登录、归属、提交、纠偏、确认、Worker 成功和失败、Redis 游标。test_progress_stream.py 测的是 Redis 层，HTTP 流仍需实测。test_service_api.py 使用旧 app.service，不能用它代替 FastAPI 联调。

**验收顺序**

1. 回归全绿。同一用户并发重试仅生成一条任务和一条 Outbox。投递报错后仍可重试。
2. 用真实 HTTP 和独立进程跑通父子任务，报告非空，重复确认返回同一经验 ID。另测失败、断线续传和进度服务不可用。
3. 用相同环境跑不同并发，得到可复查的逐任务记录、P50/P95、成功率和事件完整率。先建立本机基线，再决定是否优化。

## 2. 先补 pytest

### 2.1 修改 review-gateway/tests/conftest.py

现有 fixture 每轮清表，结束时 drop_all。文件顶部加入以下导入，并在检查 TEST_DATABASE_URL 非空后、赋给 DATABASE_URL 前插入判断。下面约定测试库专用名称为 creator_review_test，先确认该库可以丢弃。

```python
from sqlalchemy.engine import make_url

if make_url(TEST_DATABASE_URL).database != "creator_review_test":
    raise RuntimeError("pytest 只能连接专用库 creator_review_test")
```

### 2.2 修改 review-gateway/tests/test_task_submission.py

文件顶部补前三行导入，末尾追加测试。复用本文件的用户、登录、请求体和请求头辅助函数。两个请求通过现有 api_client 的依赖覆盖各取自己的数据库连接。主线程只在请求结束后查库。

```python
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from app.models import Task, TaskOutbox


def test_concurrent_retry_creates_one_outbox(api_client, db_session):
    user = create_user(db_session, username=f"race_{uuid4().hex}")
    token = login(api_client, username=user.username)
    headers = make_headers(token=token, idempotency_key=str(uuid4()))
    gate = Barrier(2)

    def submit():
        gate.wait(timeout=5)
        response = api_client.post("/api/tasks", headers=headers, json=make_payload())
        assert response.status_code == 202, response.text
        return response.json()["task_id"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(submit) for _ in range(2)]
        ids = [f.result() for f in futures]

    task = db_session.query(Task).filter_by(user_id=user.id).one()
    assert ids == [str(task.id)] * 2
    row = db_session.query(TaskOutbox).filter_by(task_id=task.id).one()
    assert row.published_at is None
```

Barrier 让请求尽量同时出发，不能保证每次都触发数据库唯一约束冲突。不要对整个测试集使用 pytest -n 并行清库。

### 2.3 新增 review-gateway/tests/test_dispatch_outbox.py

dispatch_one() 自己打开 Session，因此先提交测试数据，随后每次 refresh 检查数据库。conftest 在导入 app.database 前已经切到测试库。这里替换发送函数，避免真实发消息。

```python
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.models import TaskOutbox, User
from app.repository import SqlTaskRepository
from scripts.dispatch_outbox import dispatch_one


def test_dispatch_recovers_after_broker_error(db_session):
    user = User(username="dispatch-test", password_hash="unused")
    db_session.add(user)
    db_session.flush()
    task = SqlTaskRepository(db_session).submit_task(
        user_id=user.id, idempotency_key=str(uuid4()), fingerprint="sample",
        video_input="BV1HgHP6BEjj", user_question="评论为什么少？",
    )
    row = db_session.query(TaskOutbox).filter_by(task_id=task.id).one()
    with patch("scripts.dispatch_outbox.celery_app.send_task") as send:
        send.side_effect = ConnectionError("broker unavailable")
        with pytest.raises(ConnectionError):
            dispatch_one()
        db_session.refresh(row)
        assert row.published_at is None

        send.reset_mock(side_effect=True)
        assert dispatch_one() is True
        db_session.refresh(row)
        assert row.published_at is not None
        assert dispatch_one() is False
        send.assert_called_once_with(
            "creator_review.run_task", args=[str(task.id)],
            task_id=str(task.id), retry=False,
        )
```

这覆盖发送前失败。发送成功但数据库提交前崩溃仍可能重投。现有 Worker 只跳过终态，两个 Worker 同时读到进行中任务仍可能重复执行。不能据此宣称恰好执行一次。

### 2.4 运行测试

以下 PowerShell 从仓库根目录开始。沿用 creator_env 和阶段七 Agent 依赖。若缺测试工具，可用 python -m pip install pytest httpx，使用 uv 管理时用 uv pip install --python .\creator_env\Scripts\python.exe pytest httpx。

```powershell
. .\creator_env\Scripts\Activate.ps1
docker compose -f integration/docker-compose.yml up -d --wait
docker compose -f integration/docker-compose.yml exec postgres psql -U creator_review -d creator_review -c "\l"
# 仅在列表里没有对应库时分别创建
docker compose -f integration/docker-compose.yml exec postgres createdb -U creator_review creator_review_test
docker compose -f integration/docker-compose.yml exec postgres createdb -U creator_review creator_review_bench

$env:TEST_DATABASE_URL="postgresql+psycopg://creator_review:creator_review@localhost:5432/creator_review_test"
$env:TEST_PROGRESS_REDIS_URL="redis://localhost:6379/14"
Set-Location review-gateway
python -m pytest tests/test_task_submission.py tests/test_dispatch_outbox.py -q
python -m pytest tests -q
```

pytest 使用 create_all，无法证明 Alembic 已升级。下面单独验证迁移，避免再次出现 tasks.idempotency_key 缺列。

## 3. 真实联调

### 3.1 启动环境

在 A、B、C、D 四个 PowerShell 窗口中各自从仓库根目录执行公共段。复用阶段七的真实 Agent 配置。示例用独立联调库和两个空闲 Redis DB，确保没有其他 Worker 监听该 broker。公共段的 JWT 密钥仅限本机临时实验。

```powershell
. .\creator_env\Scripts\Activate.ps1
$env:PYTHONPATH=(Resolve-Path .\agent-core\src).Path
$env:DATABASE_URL="postgresql+psycopg://creator_review:creator_review@localhost:5432/creator_review_bench"
$env:CELERY_BROKER_URL="redis://localhost:6379/10"
$env:PROGRESS_REDIS_URL="redis://localhost:6379/11"
$env:JWT_SECRET="stage-eight-local-only-change-this-key"
$env:PYTHONUTF8="1"
Set-Location review-gateway
```

A 窗口先升级并创建专用账号（用户名输入 bench，已建账号跳过 create_user），再启动 API。

```powershell
python -m alembic upgrade head
python -m alembic current
python -m alembic heads
python -m scripts.create_user
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

确认 current 与 heads 版本一致。B 窗口启动真实 Worker。

```powershell
python -m celery -A worker.celery_app:celery_app worker -P solo -l INFO
```

C 窗口持续投递。原脚本遇到空表或达到 100 条就退出。用同一 Python 进程定时调用，减少反复启动的开销。Ctrl+C 停止。异常退出时查明原因后重新启动。

```powershell
python -c "import time; from scripts.dispatch_outbox import dispatch_one; exec('while True:\n    if not dispatch_one(): time.sleep(0.2)')"
```

### 3.2 新增 integration/scripts/smoke_review.py

D 窗口运行。用 Python 直接解码 JSON，避免上次 PowerShell 中文显示问题。不要用 python -O，示例使用 assert 做验收。

```python
from getpass import getpass
from time import monotonic, sleep
from uuid import uuid4

import httpx


def submit(client, path, body):
    headers = {"Idempotency-Key": str(uuid4())}
    response = client.post(path, json=body, headers=headers)
    assert response.status_code == 202, response.text
    task_id = response.json()["task_id"]
    print("提交成功", task_id, flush=True)
    deadline = monotonic() + 600
    while monotonic() < deadline:
        detail = client.get(f"/api/tasks/{task_id}").raise_for_status().json()
        if detail["status"] in ("SUCCEEDED", "FAILED"):
            assert detail["task_id"] == task_id
            return detail
        sleep(1)
    raise TimeoutError(task_id)


with httpx.Client(base_url="http://127.0.0.1:8000", timeout=15) as client:
    login = client.post("/api/auth/login", json={"username": "bench", "password": getpass()})
    token = login.raise_for_status().json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"
    body = {"video_input": "BV1HgHP6BEjj", "user_question": "为什么评论少？"}
    parent = submit(client, "/api/tasks", body)
    assert parent["status"] == "SUCCEEDED", parent["error"]
    assert parent["result"]["report"].strip()
    pid = parent["task_id"]
    child = submit(client, f"/api/tasks/{pid}/corrections", {"correction": "结合视频时长分析"})
    assert child["status"] == "SUCCEEDED", child["error"]
    assert child["parent_task_id"] == pid and child["result"]["report"].strip()
    path = f"/api/tasks/{child['task_id']}/confirmation"
    ids = []
    for _ in range(2):
        saved = client.post(path, json={"satisfied": True}).raise_for_status().json()
        assert saved["status"] == "saved"
        ids.append(saved["experience_id"])
    assert ids[0] and ids[0] == ids[1]
    failed = submit(client, "/api/tasks", {**body, "video_input": "invalid"})
    assert failed["status"] == "FAILED" and failed["error"]["code"] == "AGENT_EXECUTION_FAILED"
    assert failed["finished_at"] and failed["result"] is None
    print("联调通过", ids[0])
```

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
python ..\integration\scripts\smoke_review.py
```

先确认示例 BV 对你的采集环境可用。前两条会真实调用 Agent，可能产生费用。第三条符合非空字符串校验，由 app/agent_runner.py 在调用模型前拒绝。/health 只表示 API 存活。

### 3.3 手动验收 SSE

在 D 窗口用刚才打印的成功任务 ID，24 小时内测试。用 curl.exe -N 直接看流。第一条 id 形如 1730000000000-0。

```powershell
$cred=Get-Credential -UserName bench -Message "联调账号"
$body=@{username="bench";password=$cred.GetNetworkCredential().Password} | ConvertTo-Json
$token=(Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/auth/login -ContentType application/json -Body ([Text.Encoding]::UTF8.GetBytes($body))).access_token
$id=Read-Host "任务 UUID"
$url="http://127.0.0.1:8000/api/tasks/$id/events"
curl.exe -N -i -H "Authorization: Bearer $token" $url
$cursor=Read-Host "第一条事件的 id"
curl.exe -N -i -H "Authorization: Bearer $token" -H "Last-Event-ID: $cursor" $url
curl.exe -i -H "Authorization: Bearer $token" -H "Last-Event-ID: bad" $url
```

- 首次读取应有 step_changed/planning 和 completed。失败任务应为 step_changed/planning 和 failed。当前有效 Worker 没有发布 worker_received，创建接口也没有发布 task_accepted。
- 续传只收到游标之后的事件。错误游标返回 400。换另一个用户的令牌应为 404，去掉认证应为 401。
- 用最后一条事件 ID 重连，约 5 秒无新事件后应收到无 id 的 task_snapshot，状态与详情一致。冒号开头的 ping 不算事件。
- 单独验证降级时，在 A 窗口停 API，临时把 PROGRESS_REDIS_URL 指向本机未监听端口如 redis://127.0.0.1:6399/11，再启动 API。首次订阅应为 503，普通 GET 仍为 200。恢复公共段配置再启动。不要关掉和 broker 共用的 Redis。

## 4. 性能验证

### 4.1 新增 review-gateway/scripts/bench_worker.py

只替换本进程内 Worker 调用 Agent 的函数。数据库、消息投递和 Redis 仍用真实服务。先等待真实任务完成并停止 B 的真实 Worker，确认专用队列没有其他任务。测试报告不会用于业务。

```python
import time
from unittest.mock import patch

from worker.tasks import celery_app


def fake_review(task):
    time.sleep(0.5)
    return {
        "report": "本地压测报告", "summary": "模拟执行 500ms",
        "evidence": [], "hypotheses": [], "data_limitations": [], "comment_counts": {},
    }


if __name__ == "__main__":
    with patch("worker.tasks.run_agent_review", fake_review):
        celery_app.worker_main(["worker", "-P", "solo", "-l", "INFO"])
```

B 窗口运行 python -m scripts.bench_worker。A、C 保持运行。结束后停掉替身 Worker，切回真实 Worker 前先确认测试任务已排空。

### 4.2 新增 integration/loadtest/run_load.py

采用固定并发，每个并发槽从提交一直占用到终态和事件检查完成。登录一次，逐任务生成新 UUID。并行订阅 SSE 和轮询详情，避免流断开后把成功任务算成失败。示例适配当前单行 data 格式和 Python 3.10。

```python
import asyncio
import json
import math
import sys
from datetime import datetime
from getpass import getpass
from time import perf_counter
from uuid import uuid4

import httpx


async def watch(client, path, row, start):
    try:
        async with client.stream("GET", path + "/events") as stream:
            stream.raise_for_status()
            async for line in stream.aiter_lines():
                if not line.startswith("data:"):
                    continue
                event = json.loads(line[5:])
                if "event_id" not in event:
                    row["fallback"] = event.get("status", event.get("code", "unknown"))
                    return
                if event["task_id"] != row["id"]:
                    row["stream_error"] = "wrong task"
                    return
                row.setdefault("first_ms", (perf_counter() - start) * 1000)
                row["events"].append(event["type"])
                if event["type"] in ("completed", "failed"):
                    return
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        row["stream_error"] = str(exc)


async def poll(client, path, row, start):
    while True:
        detail = (await client.get(path)).raise_for_status().json()
        row["status"] = detail["status"]
        if detail["status"] in ("SUCCEEDED", "FAILED"):
            row["end_ms"] = (perf_counter() - start) * 1000
            row["error_code"] = (detail["error"] or {}).get("code")
            created, started, finished = [
                datetime.fromisoformat(detail[k].replace("Z", "+00:00"))
                for k in ("created_at", "started_at", "finished_at")
            ]
            row["wait_ms"] = (started - created).total_seconds() * 1000
            row["worker_ms"] = (finished - started).total_seconds() * 1000
            return
        await asyncio.sleep(0.5)


async def one(client, gate):
    async with gate:
        row = {"events": [], "status": "UNKNOWN"}
        start = perf_counter()
        try:
            response = await client.post(
                "/api/tasks", headers={"Idempotency-Key": str(uuid4())},
                json={"video_input": "BV1HgHP6BEjj", "user_question": "评论为什么少？"},
            )
            row["http"] = response.status_code
            if response.status_code != 202:
                return row
            row["api_ms"] = (perf_counter() - start) * 1000
            row["id"] = response.json()["task_id"]
            path = "/api/tasks/" + row["id"]
            jobs = [asyncio.create_task(fn(client, path, row, start)) for fn in (watch, poll)]
            try:
                await asyncio.wait_for(asyncio.gather(*jobs), timeout=120)
            finally:
                for job in jobs:
                    job.cancel()
                await asyncio.gather(*jobs, return_exceptions=True)
        except (asyncio.TimeoutError, httpx.HTTPError, ValueError, KeyError, AttributeError) as exc:
            row["error"] = repr(exc)
        return row


def summarize(rows):
    accepted = [r for r in rows if "id" in r]
    terminal = {"SUCCEEDED": "completed", "FAILED": "failed"}
    complete = sum(
        r["status"] in terminal and r["events"] == ["step_changed", terminal[r["status"]]]
        for r in accepted
    )
    print("提交", len(rows), "受理", len(accepted), "唯一ID", len({r["id"] for r in accepted}))
    print("成功/提交", sum(r["status"] == "SUCCEEDED" for r in rows), "/", len(rows))
    print("完整事件/受理", complete, "/", len(accepted))
    print("失败", sum(r["status"] == "FAILED" for r in rows),
          "超时或请求异常", sum("error" in r for r in rows))
    for key in ("api_ms", "wait_ms", "worker_ms", "first_ms", "end_ms"):
        values = sorted(r[key] for r in rows if key in r)
        if values:
            p50, p95 = [values[math.ceil(len(values) * p) - 1] for p in (0.5, 0.95)]
            print(key, len(values), f"P50={p50:.1f} P95={p95:.1f}")
        else:
            print(key, "无样本")


async def main(n, concurrency):
    gate = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(base_url="http://127.0.0.1:8000", timeout=15) as client:
        login = await client.post("/api/auth/login", json={"username": "bench", "password": getpass()})
        token = login.raise_for_status().json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"
        start = perf_counter()
        rows = await asyncio.gather(*(one(client, gate) for _ in range(n)))
        elapsed = perf_counter() - start
    filename = f"load-{n}-{concurrency}-{uuid4().hex[:8]}.json"
    with open(filename, "w", encoding="utf-8") as file:
        json.dump(rows, file, ensure_ascii=False, indent=2)
    print(filename, "总秒数", round(elapsed, 2), "成功任务/秒",
          round(sum(r["status"] == "SUCCEEDED" for r in rows) / elapsed, 2))
    summarize(rows)


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]), int(sys.argv[2])))
```

### 4.3 D 窗口运行

先确认 B 显示测试 Worker 就绪。参数依次为总任务数和并发数。先预热 3 条，检查 worker_ms 约为 500 毫秒且报告是模拟内容，再继续。每档建议跑 3 轮。

```powershell
Set-Location ..\integration\loadtest
python run_load.py 3 1
python run_load.py 100 1
python run_load.py 100 5
python run_load.py 100 10
```

首次可用 10 条排错。不要把 10 条样本的 P95 当作稳定结论。每轮保留 JSON，检查异常行，勿提交包含本地数据的文件。若遇超时，先确认积压清空再跑下一轮。

### 4.4 修改 integration/loadtest/README.md

替换原占位说明。写明日期、提交版本、CPU/内存、Python 版本、API 进程数、Worker 数及池类型、替身耗时、投递间隔、轮询间隔、运行命令和原始记录位置。每轮填一行，延迟单位 ms，每格填 P50 / P95。

| 总量/并发 | 受理/提交 | 成功/提交 | 完整/受理 | API | 排队 | Worker | 首事件 | 端到端 | 成功数/秒 |
|---|---|---|---|---|---|---|---|---|---|
| 100/1 | 待测 | | | | | | | | |
| 100/5 | 待测 | | | | | | | | |
| 100/10 | 待测 | | | | | | | | |

- API 从发起 POST 到收到 202。排队为 started_at − created_at，包含 Outbox 等待、投递和 broker 排队。Worker 为 finished_at − started_at，包含 Agent 和部分数据库开销。
- 首事件从发起 POST 到首条有 ID 的业务事件。端到端到客户端首次查到终态，含约 0～500 ms 的轮询误差。延迟只统计有该字段的样本，必须同时报告样本数和异常数。
- 当前契约下，完整事件要求按顺序出现 step_changed 和与数据库终态一致的 completed 或 failed。只有快照时仍可算任务成功，事件记不完整。无受理时完整率记 N/A。若以后新增中间事件，要同步调整断言。
- 建议本地无故障验收目标为 100 条全部受理、100 个不同 ID、全部成功、事件完整、无超时。可先试用提交 P95 ≤ 500 ms 作为观察线，超线先复跑定位。这是练习目标，尚无实测 SLA。
- 单个 solo Worker 每条休眠 0.5 秒，理论上限约 2 条/秒。若并发提高后吞吐接近上限、Worker 耗时平稳、排队和首事件变慢，优先检查 Worker 容量。若 PENDING 持续，按下表查。真实模型耗时与替身结果分开。

## 5. 排错与收尾

在仓库根目录执行以下只读查询，把输出和 JSON 的任务 ID 对照。

```powershell
docker compose -f integration/docker-compose.yml exec postgres psql -U creator_review -d creator_review_bench -c "SELECT t.id,t.status,o.published_at,t.started_at,t.finished_at FROM tasks t LEFT JOIN task_outbox o ON o.task_id=t.id ORDER BY t.created_at DESC LIMIT 20;"
```

| 现象 | 先检查 |
|---|---|
| 202 后 PENDING，published_at 为空 | C 是否持续运行、数据库和 broker 地址、发送异常 |
| 已投递但 started_at 为空 | B 是否就绪、任务名是否注册、B 与 C 的 Redis DB 是否一致 |
| RUNNING 长时间不结束 | Worker 日志、Agent 外部调用、进程是否中断 |
| SUCCEEDED 但仅有快照 | A 与 B 的 PROGRESS_REDIS_URL、发布异常和事件过期时间 |
| 500 提示缺列 | A 的 DATABASE_URL 与 Alembic current、heads 是否对应 |

最后停止专用测试进程，保留报告和失败任务 ID。阶段八完成的证据是 pytest 输出、真实父子任务和经验 ID、失败与续传记录、分档性能表和一段基于数据的瓶颈判断。
