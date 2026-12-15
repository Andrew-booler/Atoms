"""用户级工具开关接口集成测试：真实 PostgreSQL、受控环境变量、零真实 AI。

覆盖：框架关闭时的空列表与 404、只读工具列出、保存后持久化、跨用户隔离、
未知/写工具拒绝，以及保存后 function-calling 暴露集合随之收敛。
"""
import pytest

from services import agent_tool_calling, tool_executor, user_tool_settings
from services.tool_executor import PROJECT_READ
from services.tool_registry import (
    TOOL_OPERATION_WRITE,
    TOOL_SOURCE_BUILTIN,
    ToolInput,
    ToolSpec,
    register_tool,
    unregister_tool,
)
from testing import studio_app as host

API = "/api/v1/user/tools"
FLAG = tool_executor.TOOL_FRAMEWORK_FLAG


class _WriteInput(ToolInput):
    pass


async def _noop(ctx, payload):
    return {}


@pytest.fixture
def framework_on(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)


async def test_framework_off_returns_empty_and_rejects_update(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)

    response = await client.get(API)
    assert response.status_code == 200
    body = response.json()
    assert body["framework_enabled"] is False
    assert body["tools"] == []

    rejected = await client.put(API, json={"tools": [{"key": "project_overview", "enabled": False}]})
    assert rejected.status_code == 404
    assert rejected.json()["code"] == "TOOL_NOT_FOUND"


async def test_lists_only_read_builtin_tools(client, framework_on):
    response = await client.get(API)
    assert response.status_code == 200
    body = response.json()
    assert body["framework_enabled"] is True
    keys = {item["key"] for item in body["tools"]}
    assert {"project_overview", "version_history", "artifact_digest", "security_scan"} <= keys
    assert all(item["operation"] == "read" for item in body["tools"])
    assert all(item["enabled"] is True for item in body["tools"])


async def test_disable_persists_and_hides_from_function_calling(client, framework_on):
    saved = await client.put(
        API, json={"tools": [{"key": "project_overview", "enabled": False}]}
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["message"] == "工具开关已保存。"
    flags = {item["key"]: item["enabled"] for item in body["tools"]}
    assert flags["project_overview"] is False
    assert flags["security_scan"] is True

    again = await client.get(API)
    flags = {item["key"]: item["enabled"] for item in again.json()["tools"]}
    assert flags["project_overview"] is False

    # 保存后同一个用户的 function-calling 暴露集合不再包含被关闭的工具。
    async with host.sessions() as session:
        async with user_tool_settings.scope_for_user(session, host.TEST_USER_ID):
            names = {
                item["function"]["name"]
                for item in agent_tool_calling.tool_definitions()
            }
        assert "project_overview" not in names
        assert "security_scan" in names

        # 还原后恢复暴露。
        async with user_tool_settings.scope_for_user(session, host.OTHER_USER_ID):
            others = {
                item["function"]["name"]
                for item in agent_tool_calling.tool_definitions()
            }
        assert "project_overview" in others

    enabled = await client.put(
        API, json={"tools": [{"key": "project_overview", "enabled": True}]}
    )
    flags = {item["key"]: item["enabled"] for item in enabled.json()["tools"]}
    assert flags["project_overview"] is True


async def test_settings_are_isolated_between_users(client, framework_on, other_headers):
    disabled = await client.put(
        API, json={"tools": [{"key": "version_history", "enabled": False}]}
    )
    assert disabled.status_code == 200

    other = await client.get(API, headers=other_headers)
    flags = {item["key"]: item["enabled"] for item in other.json()["tools"]}
    assert flags["version_history"] is True


async def test_rejects_unknown_and_write_tools(client, framework_on):
    unknown = await client.put(API, json={"tools": [{"key": "not-exists", "enabled": False}]})
    assert unknown.status_code == 404
    assert unknown.json()["code"] == "TOOL_NOT_FOUND"

    unregister_tool("it_write")
    register_tool(
        ToolSpec(
            name="it_write",
            description="写工具",
            source=TOOL_SOURCE_BUILTIN,
            permission=PROJECT_READ,
            project_scoped=False,
            input_model=_WriteInput,
            handler=_noop,
            operation=TOOL_OPERATION_WRITE,
        )
    )
    try:
        write = await client.put(
            API, json={"tools": [{"key": "it_write", "enabled": False}]}
        )
    finally:
        unregister_tool("it_write")
    assert write.status_code == 403
    assert write.json()["code"] == "TOOL_PERMISSION_DENIED"
