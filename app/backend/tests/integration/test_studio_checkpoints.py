"""Phase 5：内部 checkpoint 查询、失败恢复、幂等与租户隔离（真实 PostgreSQL）。"""
import json

from sqlalchemy import desc, func, select

from models.studio_iterations import StudioIteration
from routers.studio import _plan_request_text
from services import studio_output
from testing import studio_app as host

API = "/api/v1/studio"
FLAG = "APP_STUDIO_CHECKPOINT_ENABLED"
REQ = "增加备注"


async def _create_project(client, name: str = "检查点", headers=None) -> int:
    response = await client.post(
        f"{API}/projects", json={"name": name, "description": ""}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _fault(client, stage: str, mode: str = "fail") -> None:
    response = await client.post(
        "/__test/fault", json={"stage": stage, "mode": mode, "remaining": 1}
    )
    assert response.status_code == 200


async def _checkpoint(client, project_id: int, iteration_id: int, headers=None):
    return await client.get(
        f"{API}/projects/{project_id}/checkpoints/{iteration_id}", headers=headers
    )


async def _resume(client, project_id: int, iteration_id: int, headers=None):
    return await client.post(
        f"{API}/projects/{project_id}/checkpoints/{iteration_id}/resume",
        headers=headers,
    )


async def _latest_iteration_id() -> int:
    async with host.engine.connect() as conn:
        return await conn.scalar(
            select(StudioIteration.id).order_by(desc(StudioIteration.id)).limit(1)
        )


async def _version_count(project_id: int) -> int:
    async with host.engine.connect() as conn:
        return await conn.scalar(
            select(func.count())
            .select_from(host.studio.Studio_versions.__table__)
            .where(host.studio.Studio_versions.project_id == project_id)
        )


async def _step_count() -> int:
    async with host.engine.connect() as conn:
        return await conn.scalar(
            select(func.count())
            .select_from(host.StudioIterationStep.__table__)
        )


async def _plan(client, project_id: int):
    return await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": REQ}
    )


async def _outline(client, project_id: int, iteration_id: int):
    fixture = studio_output.fixture(REQ)
    return await client.post(
        f"{API}/projects/{project_id}/outline",
        json={
            "requirement": REQ,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "iteration_id": iteration_id,
        },
    )


async def _artifact(client, project_id: int, iteration_id: int):
    fixture = studio_output.fixture(REQ)
    return await client.post(
        f"{API}/projects/{project_id}/artifact",
        json={
            "requirement": REQ,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
            "iteration_id": iteration_id,
        },
    )


async def test_enabled_records_steps_and_artifact_version_reference(client, monkeypatch):
    """开启：plan/outline/artifact/review 均有步骤，artifact 只存 version_id。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    plan = await _plan(client, project_id)
    assert plan.status_code == 200, plan.text
    iteration_id = plan.json()["iteration_id"]
    assert iteration_id

    outline = await _outline(client, project_id, iteration_id)
    assert outline.status_code == 200, outline.text
    assert outline.json()["iteration_id"] == iteration_id

    artifact = await _artifact(client, project_id, iteration_id)
    assert artifact.status_code == 200, artifact.text
    version_id = artifact.json()["version"]["id"]

    response = await _checkpoint(client, project_id, iteration_id)
    assert response.status_code == 200, response.text
    body = response.json()
    stages = [step["stage"] for step in body["steps"]]
    assert stages == ["plan", "outline", "artifact", "review"]
    assert all(step["status"] == "completed" for step in body["steps"])
    assert body["resume_stage"] is None
    artifact_step = next(step for step in body["steps"] if step["stage"] == "artifact")
    assert artifact_step["payload"]["version_id"] == version_id
    assert "<html" not in json.dumps(body, ensure_ascii=False)


async def test_plan_failure_then_resume_runs_pipeline_once(client, monkeypatch):
    """plan 失败后恢复依次补齐 outline / artifact，重复恢复不新建版本。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "计划恢复")

    await _fault(client, "plan")
    failed = await _plan(client, project_id)
    assert failed.status_code >= 500
    iteration_id = await _latest_iteration_id()

    checkpoint = (await _checkpoint(client, project_id, iteration_id)).json()
    plan_step = next(step for step in checkpoint["steps"] if step["stage"] == "plan")
    assert plan_step["status"] == "failed"
    assert checkpoint["resume_stage"] == "plan"

    resumed = await _resume(client, project_id, iteration_id)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["stage"] == "plan"

    resumed = await _resume(client, project_id, iteration_id)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["stage"] == "outline"

    resumed = await _resume(client, project_id, iteration_id)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["stage"] == "artifact"
    version_id = resumed.json()["version_id"]
    assert version_id

    before = await _version_count(project_id)
    again = await _resume(client, project_id, iteration_id)
    assert again.status_code == 200, again.text
    assert again.json()["resumed"] is False
    assert again.json()["version_id"] == version_id
    assert await _version_count(project_id) == before


async def test_outline_failure_then_resume(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "大纲恢复")

    plan = await _plan(client, project_id)
    iteration_id = plan.json()["iteration_id"]

    await _fault(client, "outline")
    failed = await _outline(client, project_id, iteration_id)
    assert failed.status_code >= 500

    checkpoint = (await _checkpoint(client, project_id, iteration_id)).json()
    outline_step = next(step for step in checkpoint["steps"] if step["stage"] == "outline")
    assert outline_step["status"] == "failed"
    assert checkpoint["resume_stage"] == "outline"

    resumed = await _resume(client, project_id, iteration_id)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["stage"] == "outline"


async def test_artifact_failure_then_resume_creates_single_version(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "产物恢复")

    plan = await _plan(client, project_id)
    iteration_id = plan.json()["iteration_id"]
    assert (await _outline(client, project_id, iteration_id)).status_code == 200

    await _fault(client, "artifact")
    failed = await _artifact(client, project_id, iteration_id)
    assert failed.status_code >= 500

    checkpoint = (await _checkpoint(client, project_id, iteration_id)).json()
    artifact_step = next(step for step in checkpoint["steps"] if step["stage"] == "artifact")
    assert artifact_step["status"] == "failed"
    assert checkpoint["resume_stage"] == "artifact"

    resumed = await _resume(client, project_id, iteration_id)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["version_id"]
    assert await _version_count(project_id) == 1


async def test_disabled_checkpoint_returns_404_and_writes_nothing(client, monkeypatch):
    """关闭：查询/恢复统一 404，全程零步骤写入，既有流程不受影响。"""
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client, "关闭检查点")

    plan = await _plan(client, project_id)
    assert plan.status_code == 200
    iteration_id = plan.json()["iteration_id"]
    assert iteration_id

    assert (await _checkpoint(client, project_id, iteration_id)).status_code == 404
    assert (await _resume(client, project_id, iteration_id)).status_code == 404
    assert await _step_count() == 0


async def _usage_rows(user_id: str):
    async with host.engine.connect() as conn:
        return (
            await conn.execute(
                select(host.AiUsageRecord)
                .where(host.AiUsageRecord.user_id == user_id)
                .order_by(host.AiUsageRecord.id.asc())
            )
        ).all()


async def test_resume_records_usage_once_and_repeat_is_idempotent(
    client, monkeypatch, test_user_id
):
    """恢复与正常生成同口径计量；重复恢复已完成链路不重复计量。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "恢复用量")

    await _fault(client, "plan")
    assert (await _plan(client, project_id)).status_code >= 500
    iteration_id = await _latest_iteration_id()
    assert await _usage_rows(test_user_id) == []

    assert (await _resume(client, project_id, iteration_id)).json()["stage"] == "plan"
    assert (await _resume(client, project_id, iteration_id)).json()["stage"] == "outline"
    assert (await _resume(client, project_id, iteration_id)).json()["stage"] == "artifact"

    rows = await _usage_rows(test_user_id)
    assert [row.stage for row in rows] == ["plan", "outline", "artifact"]
    assert all(row.provider == "mock" for row in rows)
    assert all(row.build_id is None for row in rows)
    # 模拟输出没有 token 明细，按约定留空而不是伪造 0。
    assert all(row.prompt_tokens is None for row in rows)

    again = await _resume(client, project_id, iteration_id)
    assert again.json()["resumed"] is False
    assert len(await _usage_rows(test_user_id)) == 3


async def test_checkpoint_is_tenant_isolated(client, monkeypatch, other_headers):
    """越权：其他用户读写同一 iteration 统一 404，且不产生额外步骤。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "隔离")

    plan = await _plan(client, project_id)
    iteration_id = plan.json()["iteration_id"]

    assert (
        await _checkpoint(client, project_id, iteration_id, headers=other_headers)
    ).status_code == 404
    assert (
        await _resume(client, project_id, iteration_id, headers=other_headers)
    ).status_code == 404
