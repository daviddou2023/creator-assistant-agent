from getpass import getpass
from time import monotonic, sleep
from uuid import uuid4

import httpx


def submit(client, path, body):
    """提交任务，并等待任务进入终态。"""

    # 每次创建新任务使用新的幂等键
    headers = {
        "Idempotency-Key": str(uuid4())
    }

    response = client.post(
        path,
        json=body,
        headers=headers,
    )

    assert response.status_code == 202, response.text

    task_id = response.json()["task_id"]

    print("提交成功", task_id, flush=True)

    # 最长等待600秒
    deadline = monotonic() + 600

    while monotonic() < deadline:

        detail = client.get(
            f"/api/tasks/{task_id}"
        ).raise_for_status().json()

        if detail["status"] in ("SUCCEEDED", "FAILED"):

            assert detail["task_id"] == task_id

            return detail

        sleep(1)

    raise TimeoutError(task_id)


with httpx.Client(
    base_url="http://127.0.0.1:8000",
    timeout=15,
) as client:

    # 1. 登录
    login = client.post(
        "/api/auth/login",
        json={
            "username": "bench",
            "password": getpass(),
        },
    )

    token = login.raise_for_status().json()["access_token"]

    client.headers["Authorization"] = f"Bearer {token}"

    # 2. 创建父任务
    body = {
        "video_input": "BV1HgHP6BEjj",
        "user_question": "为什么评论少？",
    }

    parent = submit(
        client,
        "/api/tasks",
        body,
    )

    # 3. 验证父任务
    assert parent["status"] == "SUCCEEDED", parent["error"]

    assert parent["result"]["report"].strip()

    pid = parent["task_id"]

    # 4. 提交纠偏任务
    child = submit(
        client,
        f"/api/tasks/{pid}/corrections",
        {
            "correction": "结合视频时长分析"
        },
    )

    # 5. 验证子任务
    assert child["status"] == "SUCCEEDED", child["error"]

    assert child["parent_task_id"] == pid

    assert child["result"]["report"].strip()

    # 6. 重复确认报告
    path = f"/api/tasks/{child['task_id']}/confirmation"

    ids = []

    for _ in range(2):

        saved = client.post(
            path,
            json={"satisfied": True},
        ).raise_for_status().json()

        assert saved["status"] == "saved"

        ids.append(saved["experience_id"])

    # 两次确认返回同一个经验ID
    assert ids[0] and ids[0] == ids[1]

    # 7. 测试失败任务
    failed = submit(
        client,
        "/api/tasks",
        {
            **body,
            "video_input": "invalid",
        },
    )

    assert failed["status"] == "FAILED"

    assert failed["error"]["code"] == "AGENT_EXECUTION_FAILED"

    assert failed["finished_at"]

    assert failed["result"] is None

    print("联调通过", ids[0])