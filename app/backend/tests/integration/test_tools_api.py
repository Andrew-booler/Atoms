"""Phase 6：工具发现与执行接口集成测试。

真实路由 + 真实 PostgreSQL；AI 边界仍由测试宿主受控提供者（零真实调用）。
"""
from routers.studio import _plan_request_text
from services import studio_output, tool_executor
from testing import studio_app as host  # noqa: F401 - 触发测试宿主建表

API = "/api/v1/studio"
FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
REQ = "增加备注"


async def _create_project(client, name: str = "工具", headers=None) -> int:
    response = await client.post(
        f"{API}/projects", json={"name": name, "description": ""}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _build_artifact(client, project_id: int, requirement: str = REQ) -> None:
    assert (
        await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": requirement})
    ).status_code == 200
    fixture = studio_output.fixture(requirement)
    assert (
        await client.post(
            f"{API}/projects/{project_id}/outline",
            json={"requirement": requirement, "plan_summary": _plan_request_text(fixture["plan"])},
        )
    ).status_code == 200
    assert (
        await client.post(
            f"{API}/projects/{project_id}/artifact",
            json={
                "requirement": requirement,
                "plan_summary": _plan_request_text(fixture["plan"]),
                "outline": fixture["outline"],
            },
        )
    ).status_code == 200


async def _run_tool(client, project_id: int, name: str, payload=None, headers=None):
    return await client.post(
        f"{API}/projects/{project_id}/tools/{name}/run",
        json={"input": payload or {}},
        headers=headers,
    )


async def test_disabled_framework_hides_and_rejects_tools(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client)

    listing = await client.get(f"{API}/tools")
    assert listing.status_code == 200
    assert listing.json()["tools"] == []

    response = await _run_tool(client, project_id, "project_overview")
    assert response.status_code == 404
    assert response.json()["code"] == "TOOL_NOT_FOUND"


async def test_enabled_framework_lists_builtin_tools(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    listing = await client.get(f"{API}/tools")
    assert listing.status_code == 200
    tools = listing.json()["tools"]
    assert [tool["name"] for tool in tools] == [
        "artifact_digest",
        "project_overview",
        "version_history",
    ]
    assert all(tool["source"] == "builtin" and tool["project_scoped"] for tool in tools)
    assert {tool["permission"] for tool in tools} == {"project:read", "artifact:read"}


async def test_project_overview_and_artifact_digest(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    overview = await _run_tool(client, project_id, "project_overview")
    assert overview.status_code == 200, overview.text
    assert overview.json()["output"]["id"] == project_id
    assert overview.json()["output"]["version_count"] == 0

    await _build_artifact(client, project_id)

    digest = await _run_tool(client, project_id, "artifact_digest")
    assert digest.status_code == 200, digest.text
    output = digest.json()["output"]
    assert output["available"] is True
    assert output["version_no"] == 1
    assert output["bytes"] > 0
    assert len(output["sha256_16"]) == 16
    assert output["has_doctype"] is True

    # current_version 存的是版本序号而非版本记录 id；换一个需求触发第二轮，必须取到 version_no=2。
    await _build_artifact(client, project_id, "新的第三轮")
    second = (await _run_tool(client, project_id, "artifact_digest")).json()["output"]
    assert second["available"] is True
    assert second["version_no"] == 2

    history = await _run_tool(client, project_id, "version_history", {"limit": 2})
    assert history.status_code == 200, history.text
    assert [item["version_no"] for item in history.json()["output"]["versions"]] == [2, 1]


async def test_tool_errors_are_normalized(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    unknown = await _run_tool(client, project_id, "not-exists")
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "TOOL_NOT_FOUND"

    invalid = await _run_tool(client, project_id, "version_history", {"limit": 100})
    assert invalid.status_code == 422
    assert invalid.json()["code"] == "TOOL_INPUT_INVALID"

    extra = await _run_tool(client, project_id, "project_overview", {"unexpected": True})
    assert extra.status_code == 422
    assert extra.json()["code"] == "TOOL_INPUT_INVALID"


async def test_tool_execution_is_user_scoped(client, other_headers, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    response = await _run_tool(
        client, project_id, "project_overview", headers=other_headers
    )
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"

    other_project = await _create_project(client, "他人项目", headers=other_headers)
    own = await _run_tool(
        client, other_project, "project_overview", headers=other_headers
    )
    assert own.status_code == 200
    assert own.json()["output"]["version_count"] == 0
