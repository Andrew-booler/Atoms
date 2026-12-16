"""Phase 12：任务队列接口与调度语义集成测试。

真实路由 + 真实 PostgreSQL，AI 边界仍由测试宿主受控提供者（零真实调用）。
开关默认关闭时生成路径必须与旧版逐字一致；打开后验证排队、重排、暂停/恢复、
取消、并发上限与重启恢复语义。
"""
import asyncio

import pytest
from sqlalchemy import select

from models.task_queue import TaskQueueItem
from services import task_queue
from testing import studio_app as host

API = "/api/v1/studio"
FLAG = task_queue.QUEUE_FLAG


async def _create_project(client, name: str = "队列") -> int:
    response = await client.post(f"{API}/projects", json={"name": name, "description": ""})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _plan(client, project_id: int, requirement: str = "做一个待办清单"):
    return await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": requirement}
    )


async def _tasks(project_id: int, status: str | None = None) -> list[TaskQueueItem]:
    async with host.sessions() as session:
        statement = select(TaskQueueItem).where(TaskQueueItem.project_id == project_id)
        if status is not None:
            statement = statement.where(TaskQueueItem.status == status)
        return list((await session.execute(statement)).scalars().all())


async def _run_worker_once():
    async with host.sessions() as session:
        return await task_queue.run_once(session)


async def _insert_task(project_id: int, *, status: str, position: int, user_id: str = host.TEST_USER_ID) -> int:
    async with host.sessions() as session:
        row = TaskQueueItem(
            user_id=user_id,
            project_id=project_id,
            kind="plan",
            status=status,
            paused=False,
            position=position,
            payload='{"requirement": "排队指令"}',
            result="{}",
        )
        session.add(row)
        await session.commit()
        return row.id


# ---------- 开关关闭：与旧版等价 ----------
@pytest.mark.asyncio
async def test_disabled_generation_path_never_touches_queue(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setattr(
        task_queue,
        "admit_or_enqueue",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("不得调用队列")),
    )
    project_id = await _create_project(client)
    response = await _plan(client, project_id)

    assert response.status_code == 200
    body = response.json()
    # Phase 18 起 plan 响应固定带 iteration_id；队列关闭只影响排队，不影响变更单。
    assert set(body) == {"plan", "message", "model", "iteration_id"}
    assert isinstance(body["iteration_id"], int) and body["iteration_id"] > 0
    assert await _tasks(project_id) == []


@pytest.mark.asyncio
async def test_disabled_queue_api_returns_domain_reason(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client)

    listing = await client.get(f"{API}/projects/{project_id}/tasks")
    assert listing.status_code == 200
    assert listing.json() == {"enabled": False, "tasks": []}

    enqueue = await client.post(
        f"{API}/projects/{project_id}/tasks",
        json={"kind": "plan", "payload": {"requirement": "后续指令"}},
    )
    assert enqueue.status_code == 409
    assert enqueue.json()["code"] == "TASK_QUEUE_DISABLED"


# ---------- 手动入队与列表 ----------
@pytest.mark.asyncio
async def test_enqueue_list_and_worker_executes_task(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    created = await client.post(
        f"{API}/projects/{project_id}/tasks",
        json={"kind": "plan", "payload": {"requirement": "排队后执行"}},
    )
    assert created.status_code == 201
    task_id = created.json()["id"]
    assert created.json()["status"] == "queued"
    assert created.json()["enqueued_at"] is not None

    listing = await client.get(f"{API}/projects/{project_id}/tasks")
    assert listing.json()["enabled"] is True
    assert [item["id"] for item in listing.json()["tasks"]] == [task_id]

    executed = await _run_worker_once()
    assert executed is not None and executed.id == task_id

    detail = await client.get(f"{API}/projects/{project_id}/tasks/{task_id}")
    body = detail.json()
    assert body["status"] == "succeeded"
    assert body["started_at"] is not None and body["finished_at"] is not None
    assert body["result"]["message_id"] > 0
    assert any(call["stage"] == "plan" for call in host.state["calls"])


@pytest.mark.asyncio
async def test_enqueue_rejects_invalid_payload(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    response = await client.post(
        f"{API}/projects/{project_id}/tasks",
        json={"kind": "plan", "payload": {"requirement": ""}},
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INTERNAL_VALIDATION_FAILED"


# ---------- 重排 ----------
@pytest.mark.asyncio
async def test_reorder_moves_queued_task_and_normalizes_positions(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    ids = []
    for index in range(3):
        response = await client.post(
            f"{API}/projects/{project_id}/tasks",
            json={"kind": "plan", "payload": {"requirement": f"任务{index}"}},
        )
        assert response.status_code == 201
        ids.append(response.json()["id"])

    moved = await client.post(
        f"{API}/projects/{project_id}/tasks/{ids[2]}/reorder", json={"position": 0}
    )
    assert moved.status_code == 200
    assert moved.json()["position"] == 0

    listing = await client.get(f"{API}/projects/{project_id}/tasks")
    order = [item["id"] for item in listing.json()["tasks"]]
    assert order == [ids[2], ids[0], ids[1]]
    assert [item["position"] for item in listing.json()["tasks"]] == [0, 1, 2]


@pytest.mark.asyncio
async def test_reorder_running_task_returns_409(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    running_id = await _insert_task(project_id, status="running", position=0)

    response = await client.post(
        f"{API}/projects/{project_id}/tasks/{running_id}/reorder", json={"position": 1}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "TASK_NOT_REORDERABLE"
    assert response.json()["details"]["status"] == "running"


@pytest.mark.asyncio
async def test_reorder_out_of_range_returns_422(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    task_id = await _insert_task(project_id, status="queued", position=0)

    response = await client.post(
        f"{API}/projects/{project_id}/tasks/{task_id}/reorder", json={"position": 9}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INTERNAL_VALIDATION_FAILED"


# ---------- 暂停 / 恢复 ----------
@pytest.mark.asyncio
async def test_pause_only_affects_queued_and_keeps_relative_order(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/tasks",
        json={"kind": "plan", "payload": {"requirement": "第一条"}},
    )
    second = await client.post(
        f"{API}/projects/{project_id}/tasks",
        json={"kind": "plan", "payload": {"requirement": "第二条"}},
    )
    first_id, second_id = first.json()["id"], second.json()["id"]

    paused = await client.post(f"{API}/projects/{project_id}/tasks/{second_id}/pause")
    assert paused.status_code == 200
    assert paused.json()["paused"] is True
    assert paused.json()["position"] == 1

    executed = await _run_worker_once()
    assert executed is not None and executed.id == first_id
    remaining = await _tasks(project_id, status="queued")
    assert [row.id for row in remaining] == [second_id]
    assert remaining[0].paused is True
    assert len(await _tasks(project_id, status="succeeded")) == 1

    resumed = await client.post(f"{API}/projects/{project_id}/tasks/{second_id}/resume")
    assert resumed.status_code == 200
    assert resumed.json()["paused"] is False
    assert resumed.json()["position"] == 1

    executed = await _run_worker_once()
    assert executed is not None and executed.id == second_id


@pytest.mark.asyncio
async def test_pause_running_task_returns_409_with_reason(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    running_id = await _insert_task(project_id, status="running", position=0)

    response = await client.post(f"{API}/projects/{project_id}/tasks/{running_id}/pause")

    assert response.status_code == 409
    assert response.json()["code"] == "TASK_NOT_PAUSABLE"
    assert "已开始执行" in response.json()["details"]["reason"]


# ---------- 取消 ----------
@pytest.mark.asyncio
async def test_cancel_queued_task_and_terminal_state_is_final(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    task_id = await _insert_task(project_id, status="queued", position=0)

    cancelled = await client.post(f"{API}/projects/{project_id}/tasks/{task_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["finished_at"] is not None

    again = await client.post(f"{API}/projects/{project_id}/tasks/{task_id}/cancel")
    assert again.status_code == 409
    assert again.json()["code"] == "TASK_NOT_CANCELLABLE"


# ---------- 并发上限 ----------
@pytest.mark.asyncio
async def test_same_project_only_one_running_other_requests_are_queued(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    await client.post("/__test/fault", json={"stage": "plan", "mode": "delay", "remaining": 1})

    first, second = await asyncio.gather(
        _plan(client, project_id, "并发一"),
        _plan(client, project_id, "并发二"),
    )
    statuses = sorted([first.status_code, second.status_code])

    assert statuses == [200, 202]
    queued_response = first if first.status_code == 202 else second
    assert queued_response.json()["queued"] is True
    assert queued_response.json()["task"]["status"] == "queued"

    succeeded = await _tasks(project_id, status="succeeded")
    queued = await _tasks(project_id, status="queued")
    assert len(succeeded) == 1
    assert len(queued) == 1

    executed = await _run_worker_once()
    assert executed is not None and executed.id == queued[0].id
    assert len(await _tasks(project_id, status="succeeded")) == 2


# ---------- 重启语义 ----------
@pytest.mark.asyncio
async def test_restart_marks_running_failed_and_keeps_queued(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    running_id = await _insert_task(project_id, status="running", position=9)
    queued_id = await _insert_task(project_id, status="queued", position=0)

    async with host.sessions() as session:
        recovered = await task_queue.recover_after_restart(session)
    assert recovered == 1

    running = (await _tasks(project_id, status="failed"))[0]
    assert running.id == running_id
    assert running.error_reason == "WORKER_RESTARTED"
    assert running.finished_at is not None

    kept = (await _tasks(project_id, status="queued"))[0]
    assert kept.id == queued_id
    assert kept.position == 0

    executed = await _run_worker_once()
    assert executed is not None and executed.id == queued_id


# ---------- 越权隔离 ----------
@pytest.mark.asyncio
async def test_tasks_are_isolated_by_user(client, other_headers, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    task_id = await _insert_task(project_id, status="queued", position=0)

    listing = await client.get(f"{API}/projects/{project_id}/tasks", headers=other_headers)
    detail = await client.get(
        f"{API}/projects/{project_id}/tasks/{task_id}", headers=other_headers
    )
    pause = await client.post(
        f"{API}/projects/{project_id}/tasks/{task_id}/pause", headers=other_headers
    )

    for response in (listing, detail, pause):
        assert response.status_code == 404
        assert response.json()["code"] == "RESOURCE_NOT_FOUND"


@pytest.mark.asyncio
async def test_worker_skips_projects_with_running_task(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    await _insert_task(project_id, status="running", position=0)
    queued_id = await _insert_task(project_id, status="queued", position=1)

    assert await _run_worker_once() is None
    assert [row.id for row in await _tasks(project_id, status="queued")] == [queued_id]


# ---------- 执行失败与执行器缺失 ----------
@pytest.mark.asyncio
async def test_executor_failure_marks_task_failed_with_domain_reason(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    task_id = await _insert_task(project_id, status="queued", position=0)

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("executor boom")

    async with host.sessions() as session:
        executed = await task_queue.run_once(session, {"plan": _boom})

    assert executed is not None and executed.id == task_id
    failed = (await _tasks(project_id, status="failed"))[0]
    assert failed.error_reason == "INTERNAL_ERROR"
    assert failed.error_message == "RuntimeError"
    assert failed.finished_at is not None


@pytest.mark.asyncio
async def test_missing_executor_marks_task_failed(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)
    task_id = await _insert_task(project_id, status="queued", position=0)

    async with host.sessions() as session:
        executed = await task_queue.run_once(session, {})

    assert executed is not None and executed.id == task_id
    failed = (await _tasks(project_id, status="failed"))[0]
    assert failed.error_reason == "TASK_EXECUTOR_UNAVAILABLE"
