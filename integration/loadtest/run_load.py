import asyncio
import json
import math
import sys

from datetime import datetime
from getpass import getpass
from time import perf_counter
from uuid import uuid4

import httpx

# 实现 SSE监听函数
async def watch(client, path, row, start):

    try:
        async with client.stream(
            "GET",
            path + "/events",
        ) as stream:

            stream.raise_for_status()

            async for line in stream.aiter_lines():

                # 只处理SSE中的data字段
                if not line.startswith("data:"):
                    continue

                event = json.loads(line[5:])

                # 处理数据库快照或进度服务错误
                if "event_id" not in event:
                    row["fallback"] = event.get(
                        "status",
                        event.get("code", "unknown"),
                    )
                    return

                # 检查事件是否属于当前任务
                if event["task_id"] != row["id"]:
                    row["stream_error"] = "wrong task"
                    return

                # 记录首次收到业务事件的时间
                row.setdefault(
                    "first_ms",
                    (perf_counter() - start) * 1000,
                )

                row["events"].append(event["type"])

                # 收到终态事件后退出
                if event["type"] in ("completed", "failed"):
                    return

    except (httpx.HTTPError, ValueError, KeyError) as exc:
        row["stream_error"] = str(exc)

# 实现任务轮询和耗时统计
async def poll(client, path, row, start):

    while True:

        detail = (
            await client.get(path)
        ).raise_for_status().json()

        row["status"] = detail["status"]

        if detail["status"] in ("SUCCEEDED", "FAILED"):

            # 端到端耗时
            row["end_ms"] = (
                perf_counter() - start
            ) * 1000

            row["error_code"] = (
                detail["error"] or {}
            ).get("code")

            # 获取任务的三个时间戳
            created, started, finished = [
                datetime.fromisoformat(
                    detail[k].replace("Z", "+00:00")
                )
                for k in (
                    "created_at",
                    "started_at",
                    "finished_at",
                )
            ]

            # 排队时间
            row["wait_ms"] = (
                started - created
            ).total_seconds() * 1000

            # Worker执行时间
            row["worker_ms"] = (
                finished - started
            ).total_seconds() * 1000

            return

        await asyncio.sleep(0.5)

# 实现单个任务的完整执行流程
async def one(client, gate):

    async with gate:

        row = {
            "events": [],
            "status": "UNKNOWN",
        }

        start = perf_counter()

        try:
            response = await client.post(
                "/api/tasks",
                headers={
                    "Idempotency-Key": str(uuid4())
                },
                json={
                    "video_input": "BV1HgHP6BEjj",
                    "user_question": "评论为什么少？",
                },
            )

            row["http"] = response.status_code

            if response.status_code != 202:
                return row

            # 记录API响应时间
            row["api_ms"] = (
                perf_counter() - start
            ) * 1000

            row["id"] = response.json()["task_id"]

            path = "/api/tasks/" + row["id"]

            # 同时监听SSE和轮询数据库状态
            jobs = [
                asyncio.create_task(
                    fn(client, path, row, start)
                )
                for fn in (watch, poll)
            ]

            try:
                await asyncio.wait_for(
                    asyncio.gather(*jobs),
                    timeout=120,
                )

            finally:
                for job in jobs:
                    job.cancel()

                await asyncio.gather(
                    *jobs,
                    return_exceptions=True,
                )

        except (
            asyncio.TimeoutError,
            httpx.HTTPError,
            ValueError,
            KeyError,
            AttributeError,
        ) as exc:

            row["error"] = repr(exc)

        return row

# 实现性能统计函数
def summarize(rows):

    accepted = [
        row for row in rows
        if "id" in row
    ]

    terminal = {
        "SUCCEEDED": "completed",
        "FAILED": "failed",
    }

    # 检查事件是否完整
    complete = sum(
        row["status"] in terminal
        and row["events"] == [
            "step_changed",
            terminal[row["status"]],
        ]
        for row in accepted
    )

    print(
        "提交", len(rows),
        "受理", len(accepted),
        "唯一ID", len({row["id"] for row in accepted}),
    )

    print(
        "成功/提交",
        sum(row["status"] == "SUCCEEDED" for row in rows),
        "/",
        len(rows),
    )

    print(
        "完整事件/受理",
        complete,
        "/",
        len(accepted),
    )

    print(
        "失败",
        sum(row["status"] == "FAILED" for row in rows),
        "超时或请求异常",
        sum("error" in row for row in rows),
    )

    # 统计各项耗时
    for key in (
        "api_ms",
        "wait_ms",
        "worker_ms",
        "first_ms",
        "end_ms",
    ):

        values = sorted(
            row[key]
            for row in rows
            if key in row
        )

        if values:

            p50, p95 = [
                values[math.ceil(len(values) * p) - 1]
                for p in (0.5, 0.95)
            ]

            print(
                key,
                len(values),
                f"P50={p50:.1f} P95={p95:.1f}",
            )

        else:
            print(key, "无样本")

# 实现并发压测入口
async def main(n, concurrency):

    # 控制最大并发数
    gate = asyncio.Semaphore(concurrency)

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8000",
        timeout=15,
    ) as client:

        # 登录
        login = await client.post(
            "/api/auth/login",
            json={
                "username": "bench",
                "password": getpass(),
            },
        )

        token = login.raise_for_status().json()["access_token"]

        client.headers["Authorization"] = f"Bearer {token}"

        # 开始统计总耗时
        start = perf_counter()

        # 并发执行任务
        rows = await asyncio.gather(
            *(one(client, gate) for _ in range(n))
        )

        elapsed = perf_counter() - start

    # 保存每个任务的原始数据
    filename = (
        f"load-{n}-{concurrency}-{uuid4().hex[:8]}.json"
    )

    with open(filename, "w", encoding="utf-8") as file:
        json.dump(
            rows,
            file,
            ensure_ascii=False,
            indent=2,
        )

    # 计算吞吐量
    success = sum(
        row["status"] == "SUCCEEDED"
        for row in rows
    )

    print(
        filename,
        "总秒数",
        round(elapsed, 2),
        "成功任务/秒",
        round(success / elapsed, 2),
    )

    summarize(rows)


if __name__ == "__main__":

    asyncio.run(
        main(
            int(sys.argv[1]),
            int(sys.argv[2]),
        )
    )