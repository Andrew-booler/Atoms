"""Phase 6：工具发现与执行接口集成测试。

真实路由 + 真实 PostgreSQL；AI 边界仍由测试宿主受控提供者（零真实调用）。
"""
from core import error_codes
from core.exceptions import AppError
from routers.studio import _plan_request_text
from services import studio_output, tool_executor, tool_registry
from services.tool_registry import ToolInput, ToolSpec, register_tool, unregister_tool
from testing import studio_app as host

API = "/api/v1/studio"
FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
MULTI_FLAG = "APP_MULTI_AGENT_ENABLED"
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
        "security_scan",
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
    assert overview.json()["output"]["saved_version_count"] == 0
    assert overview.json()["output"]["draft_count"] == 0
    assert overview.json()["output"]["current_version_kind"] == "none"

    await _build_artifact(client, project_id)

    digest = await _run_tool(client, project_id, "artifact_digest")
    assert digest.status_code == 200, digest.text
    output = digest.json()["output"]
    assert output["available"] is True
    assert output["version_tag"] is None
    assert output["bytes"] > 0
    assert len(output["sha256_16"]) == 16
    assert output["has_doctype"] is True

    # 显式存为版本后，工具输出改用 tag 作为版本标识（不再暴露内部行号）。
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    first_version_id = detail["versions"][0]["id"]
    saved = await client.post(f"{API}/versions/{first_version_id}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["tag"] == "v1"
    tagged = (await _run_tool(client, project_id, "artifact_digest")).json()["output"]
    assert tagged["version_tag"] == "v1"
    assert "internal_version_no" not in tagged

    # 当前指针存的是内部行号而非版本记录 id；换一个需求触发第二轮，取到最新草稿内容。
    await _build_artifact(client, project_id, "新的第三轮")
    second = (await _run_tool(client, project_id, "artifact_digest")).json()["output"]
    assert second["available"] is True
    assert second["version_tag"] is None

    history = await _run_tool(client, project_id, "version_history", {"limit": 2})
    assert history.status_code == 200, history.text
    history_items = history.json()["output"]["versions"]
    assert [item["tag"] for item in history_items] == [None, "v1"]
    # 历史逐条标注类型：未确认草稿与已存版本不混成一个数字。
    assert [item["kind"] for item in history_items] == ["draft", "version"]

    # 一条已存版本 + 一条草稿：两个计数分别为 1 和 1，且当前内容是草稿。
    overview = (await _run_tool(client, project_id, "project_overview")).json()["output"]
    assert overview["saved_version_count"] == 1
    assert overview["draft_count"] == 1
    assert overview["current_version_tag"] is None
    assert overview["current_version_kind"] == "draft"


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
    assert own.json()["output"]["saved_version_count"] == 0
    assert own.json()["output"]["draft_count"] == 0


async def test_disabled_tool_is_hidden_and_rejected(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(tool_executor.TOOL_DISABLED_FLAG, "project_overview")
    project_id = await _create_project(client)

    listing = await client.get(f"{API}/tools")
    names = [tool["name"] for tool in listing.json()["tools"]]
    assert "project_overview" not in names
    assert names == ["artifact_digest", "security_scan", "version_history"]

    response = await _run_tool(client, project_id, "project_overview")
    assert response.status_code == 404
    assert response.json()["code"] == "TOOL_DISABLED"


async def test_write_tool_requires_confirmation(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")

    class _WriteInput(ToolInput):
        pass

    async def _write(ctx, payload):
        return {"written": True}

    unregister_tool("test_write")
    register_tool(
        ToolSpec(
            name="test_write",
            description="测试写工具",
            source=tool_registry.TOOL_SOURCE_BUILTIN,
            permission=tool_executor.PROJECT_READ,
            project_scoped=True,
            input_model=_WriteInput,
            handler=_write,
            operation=tool_registry.TOOL_OPERATION_WRITE,
        )
    )
    try:
        project_id = await _create_project(client)
        denied = await _run_tool(client, project_id, "test_write")
        assert denied.status_code == 409
        assert denied.json()["code"] == "TOOL_CONFIRMATION_REQUIRED"

        allowed = await client.post(
            f"{API}/projects/{project_id}/tools/test_write/run",
            json={"input": {}, "confirm": True},
        )
        assert allowed.status_code == 200, allowed.text
        assert allowed.json()["output"] == {"written": True}
    finally:
        unregister_tool("test_write")


async def test_mcp_tool_is_listed_as_unavailable(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")

    async def _external(ctx, payload):
        return {"ok": True}

    unregister_tool("test_mcp")
    register_tool(
        ToolSpec(
            name="test_mcp",
            description="预留的 MCP 工具",
            source=tool_registry.TOOL_SOURCE_MCP,
            permission=tool_executor.PROJECT_READ,
            project_scoped=True,
            input_model=ToolInput,
            handler=_external,
        )
    )
    try:
        listing = await client.get(f"{API}/tools")
        tools = {tool["name"]: tool for tool in listing.json()["tools"]}
        assert tools["test_mcp"]["source"] == "mcp"
        assert tools["test_mcp"]["available"] is False

        project_id = await _create_project(client)
        response = await _run_tool(client, project_id, "test_mcp")
        assert response.status_code == 503
        assert response.json()["code"] == "TOOL_SOURCE_UNAVAILABLE"
    finally:
        unregister_tool("test_mcp")


async def test_generation_has_zero_tool_calls_when_framework_disabled(
    client, monkeypatch
):
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv(MULTI_FLAG, "true")
    project_id = await _create_project(client, "零工具")

    calls = {"count": 0}
    original = tool_executor.execute_tool

    async def counted(*args, **kwargs):
        calls["count"] += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(tool_executor, "execute_tool", counted)

    response = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": REQ}
    )
    assert response.status_code == 200, response.text
    assert calls["count"] == 0
    plan_calls = [call for call in host.state["calls"] if call["stage"] == "plan"]
    assert plan_calls and "tools_context" not in plan_calls[-1]["kwargs"]


async def test_generation_injects_readonly_tool_context(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(MULTI_FLAG, "true")
    project_id = await _create_project(client, "工具注入")

    calls = {"count": 0}
    original = tool_executor.execute_tool

    async def counted(*args, **kwargs):
        calls["count"] += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(tool_executor, "execute_tool", counted)

    response = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": REQ}
    )
    assert response.status_code == 200, response.text
    assert calls["count"] == 1

    plan_calls = [call for call in host.state["calls"] if call["stage"] == "plan"]
    context = plan_calls[-1]["kwargs"].get("tools_context")
    assert context and "工具注入" in context


async def test_generation_tool_failure_degrades_and_records_handoff(
    client, monkeypatch
):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(MULTI_FLAG, "true")
    project_id = await _create_project(client, "工具降级")

    async def failing(*args, **kwargs):
        raise AppError(
            error_codes.TOOL_TIMEOUT, http_status=504, details={"tool": "project_overview"}
        )

    monkeypatch.setattr(tool_executor, "execute_tool", failing)

    response = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": REQ}
    )
    assert response.status_code == 200, response.text
    plan_calls = [call for call in host.state["calls"] if call["stage"] == "plan"]
    assert "tools_context" not in plan_calls[-1]["kwargs"]

    handoffs = await client.get(f"{API}/projects/{project_id}/agents/handoffs")
    assert handoffs.status_code == 200, handoffs.text
    failed = [row for row in handoffs.json()["handoffs"] if row["status"] == "failed"]
    assert len(failed) == 1
    assert failed[0]["stage"] == "plan"
    assert failed[0]["to_role"] == "team_leader"
    assert failed[0]["error_code"] == "TOOL_TIMEOUT"
    assert failed[0]["duration_ms"] == 0
