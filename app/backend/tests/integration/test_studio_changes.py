"""Phase 18 批次 2：统一 /changes 入口与 Iteration 同事务落库集成测试。

AI 边界仍由测试宿主的受控提供者返回固定结果；不调用真实模型。
"""
from sqlalchemy import func, select

from models.studio_iterations import StudioIteration
from models.studio_versions import Studio_versions
from routers.studio import _plan_request_text
from services import studio_output
from testing import studio_app as host

API = "/api/v1/studio"
HTML = "<!DOCTYPE html><html><head><title>改</title></head><body><h1>手改</h1></body></html>"


def _fixture(requirement: str):
    return studio_output.fixture(requirement)


async def _create_project(client, name: str = "变更入口") -> int:
    response = await client.post(f"{API}/projects", json={"name": name, "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _count_iterations(project_id: int) -> int:
    async with host.engine.connect() as conn:
        return await conn.scalar(
            select(func.count())
            .select_from(StudioIteration)
            .where(StudioIteration.project_id == project_id)
        )


async def test_changes_initial_creates_iteration_and_version_link(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    iteration_id = body["iteration_id"]
    assert isinstance(iteration_id, int)

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, iteration_id)
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.project_id == project_id
    assert iteration.change_kind == "initial"
    assert iteration.generation_mode == "full"
    assert iteration.iteration_no == 1
    assert iteration.result_version_id == version.id
    assert iteration.plan_payload()["summary"]
    assert iteration.outline_payload()["title"] == fixture["outline"]["title"]
    assert version.iteration_id == iteration.id
    assert version.change_kind == "initial"
    assert version.generation_mode == "full"
    assert version.outline_json
    manifest = iteration.context_manifest_dict()
    assert manifest is not None
    assert manifest["requirement_included"] is True
    layers = {layer["layer"]: layer for layer in manifest["layers"]}
    assert set(layers) == {"L0", "L1", "L2", "L3"}
    assert layers["L0"]["included"] is True
    assert layers["L0"]["estimated_tokens"] > 0
    assert manifest["total_estimated_tokens"] <= manifest["stage_budget"]
    assert body["message"]["meta"]["iteration_id"] == iteration.id
    assert await _count_iterations(project_id) == 1


async def test_changes_revision_persists_revision_note_and_parent(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    note = "把标题改成红色"
    second = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": note,
            "plan_summary": "",
            "outline": fixture["outline"],
            "base_version_id": base_version_id,
            "revision_note": note,
        },
    )
    assert second.status_code == 200
    body = second.json()

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.change_kind == "revision"
    assert iteration.iteration_no == 2
    assert iteration.revision_note == note
    assert iteration.parent_version_id == base_version_id
    assert version.revision_note == note
    assert version.parent_version_id == base_version_id
    assert version.change_kind == "revision"


async def test_changes_manual_html_creates_manual_edit_iteration(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "手动编辑源码",
            "html": HTML,
            "note": "加了标题",
            "base_version_id": base_version_id,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["artifact_html"] == HTML

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.change_kind == "manual_edit"
    assert iteration.revision_note == "加了标题"
    assert iteration.result_version_id == version.id
    assert version.change_kind == "manual_edit"
    assert version.revision_note == "加了标题"
    assert "加了标题" in version.label


async def test_plan_precreates_iteration_and_changes_reuses_it(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)

    planned = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": requirement}
    )
    assert planned.status_code == 200
    plan_body = planned.json()
    iteration_id = plan_body["iteration_id"]
    assert isinstance(iteration_id, int)
    async with host.sessions() as session:
        plan_iteration = await session.get(StudioIteration, iteration_id)
    assert plan_iteration.context_manifest_dict()["stage"] == "plan"

    outlined = await client.post(
        f"{API}/projects/{project_id}/outline",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(plan_body["plan"]),
            "iteration_id": iteration_id,
        },
    )
    assert outlined.status_code == 200
    assert outlined.json()["iteration_id"] == iteration_id
    async with host.sessions() as session:
        outline_iteration = await session.get(StudioIteration, iteration_id)
    assert outline_iteration.context_manifest_dict()["stage"] == "outline"

    changed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(plan_body["plan"]),
            "outline": fixture["outline"],
            "iteration_id": iteration_id,
        },
    )
    assert changed.status_code == 200
    assert changed.json()["iteration_id"] == iteration_id
    assert await _count_iterations(project_id) == 1

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, iteration_id)
    assert iteration is not None
    assert iteration.result_version_id == changed.json()["version"]["id"]
    assert iteration.context_manifest_dict()["stage"] == "artifact"


async def test_legacy_artifact_returns_iteration_id(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)

    response = await client.post(
        f"{API}/projects/{project_id}/artifact",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["iteration_id"], int)

    async with host.sessions() as session:
        version = await session.get(Studio_versions, body["version"]["id"])
    assert version is not None
    assert version.iteration_id == body["iteration_id"]
    assert version.change_kind == "initial"
    assert version.generation_mode == "full"


async def test_changes_rejects_cross_user_base_version(client, other_headers):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    async with host.sessions() as session:
        foreign = Studio_versions(
            user_id=host.OTHER_USER_ID,
            project_id=project_id,
            version_no=99,
            label="v99",
            artifact_html="<html><body>other</body></html>",
        )
        session.add(foreign)
        await session.commit()
        foreign_id = foreign.id

    denied = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "越权基线",
            "outline": fixture["outline"],
            "base_version_id": foreign_id,
        },
    )
    assert denied.status_code == 404
    # 自己的基线仍可正常使用，说明上面的 404 不是误判。
    allowed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "outline": fixture["outline"],
            "base_version_id": base_version_id,
        },
    )
    assert allowed.status_code == 200
