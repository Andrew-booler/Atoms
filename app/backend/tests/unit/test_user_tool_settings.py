"""Phase 6 第四块：用户级工具开关单元测试（零数据库、零真实 AI）。

覆盖：默认继承、仅存显式覆盖、未知/写类/部署级禁用拒绝、请求内绑定与复位、
以及 runner 对用户级禁用既暴露也执行的收敛。
"""
from typing import Any, List

import pytest

from core import error_codes
from core.exceptions import AppError, NotFoundError
from services import agent_tool_calling, tool_executor, tool_registry, user_tool_settings
from services.tool_executor import PROJECT_READ
from services.tool_registry import ToolInput, ToolSpec, register_tool, unregister_tool

FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
_REGISTERED: List[str] = []


class _Input(ToolInput):
    limit: int = 3


async def _echo(ctx, payload):
    return {"limit": payload.limit}


def _register(
    name: str,
    *,
    operation: str = tool_registry.TOOL_OPERATION_READ,
    source: str = tool_registry.TOOL_SOURCE_BUILTIN,
) -> None:
    unregister_tool(name)
    register_tool(
        ToolSpec(
            name=name,
            description="测试工具",
            source=source,
            permission=PROJECT_READ,
            project_scoped=True,
            input_model=_Input,
            handler=_echo,
            operation=operation,
        )
    )
    _REGISTERED.append(name)


@pytest.fixture(autouse=True)
def _cleanup_registry():
    yield
    for name in _REGISTERED:
        unregister_tool(name)
    _REGISTERED.clear()


class _Result:
    def __init__(self, rows: List[Any]):
        self._rows = rows

    def scalars(self):
        return self

    def all(self) -> List[Any]:
        return self._rows


class _FakeSession:
    """按调用顺序返回预置结果；用于验证查询数量与写入行为。"""

    def __init__(self, results: List[List[Any]]):
        self._results = list(results)
        self.deleted: List[Any] = []
        self.added: List[Any] = []
        self.committed = False

    async def execute(self, _stmt):
        return _Result(self._results.pop(0))

    async def delete(self, row):
        self.deleted.append(row)

    def add(self, row):
        self.added.append(row)

    async def commit(self):
        self.committed = True


class _Row:
    def __init__(self, tool_key: str, enabled: bool = False):
        self.tool_key = tool_key
        self.enabled = enabled


async def test_flag_off_hides_tools_and_rejects_updates(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    _register("uts_read")

    session = _FakeSession([])
    payload = await user_tool_settings.list_payload(session, "u1")
    assert payload == {"framework_enabled": False, "tools": [], "message": None}

    with pytest.raises(NotFoundError) as failure:
        await user_tool_settings.update_tools(session, "u1", {"uts_read": False})
    assert failure.value.code == error_codes.TOOL_NOT_FOUND
    # 开关关闭时零查询、零写入。
    assert session._results == []


async def test_default_inherits_and_lists_only_read_builtin(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    _register("uts_read")
    _register("uts_write", operation=tool_registry.TOOL_OPERATION_WRITE)
    _register("uts_mcp", source=tool_registry.TOOL_SOURCE_MCP)

    payload = await user_tool_settings.list_payload(_FakeSession([[]]), "u1")
    assert payload["framework_enabled"] is True
    items = {item["key"]: item for item in payload["tools"]}
    assert items["uts_read"]["enabled"] is True
    assert items["uts_read"]["operation"] == "read"
    assert "uts_write" not in items
    assert "uts_mcp" not in items


async def test_update_writes_override_only_when_disabling(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    _register("uts_read")

    existing = _Row("uts_read", enabled=False)
    session = _FakeSession([[existing], []])
    payload = await user_tool_settings.update_tools(session, "u1", {"uts_read": True})
    # 打开等价于删除覆盖记录，恢复默认。
    assert session.deleted == [existing]
    assert session.added == []
    assert session.committed is True
    assert payload["message"] == user_tool_settings.MESSAGE_SAVED

    session = _FakeSession([[], []])
    await user_tool_settings.update_tools(session, "u1", {"uts_read": False})
    assert session.added and session.added[0].user_id == "u1"
    assert session.added[0].tool_key == "uts_read"
    assert session.added[0].enabled is False


async def test_update_rejects_unknown_write_and_deployment_disabled(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(tool_executor.TOOL_DISABLED_FLAG, "uts_blocked")
    _register("uts_read")
    _register("uts_write", operation=tool_registry.TOOL_OPERATION_WRITE)
    _register("uts_blocked")

    session = _FakeSession([])
    with pytest.raises(NotFoundError) as unknown:
        await user_tool_settings.update_tools(session, "u1", {"not-exists": False})
    assert unknown.value.code == error_codes.TOOL_NOT_FOUND

    with pytest.raises(AppError) as write:
        await user_tool_settings.update_tools(session, "u1", {"uts_write": False})
    assert write.value.code == error_codes.TOOL_PERMISSION_DENIED
    assert write.value.details == {"tool": "uts_write", "operation": "write", "reason": "write_tool"}

    with pytest.raises(NotFoundError) as blocked:
        await user_tool_settings.update_tools(session, "u1", {"uts_blocked": True})
    assert blocked.value.code == error_codes.TOOL_DISABLED
    assert session.committed is False


async def test_scope_binds_and_resets_user_disabled(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    _register("uts_read")

    session = _FakeSession([["uts_read"]])
    async with user_tool_settings.scope_for_user(session, "u1") as disabled:
        assert disabled == frozenset({"uts_read"})
        assert tool_executor.user_disabled_tools() == frozenset({"uts_read"})
        assert "uts_read" not in {
            spec.name for spec in tool_executor.list_available_tools()
        }
        assert tool_executor.is_tool_available(tool_registry.get_tool("uts_read")) is False

    assert tool_executor.user_disabled_tools() == frozenset()
    assert "uts_read" in {spec.name for spec in tool_executor.list_available_tools()}


async def test_scope_skips_query_when_framework_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    session = _FakeSession([])
    async with user_tool_settings.scope_for_user(session, "u1") as disabled:
        assert disabled == frozenset()
    assert session._results == []


async def test_runner_respects_user_disabled_tools(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    _register("uts_read")

    async def _store(_user_id: str) -> frozenset:
        """单测替身：等价于该用户显式关闭了 uts_read。"""
        return frozenset({"uts_read"})

    runner = agent_tool_calling.ToolLoopRunner(
        user_id="u1", project_id=7, settings_loader=_store
    )
    await runner._prepare()
    assert "uts_read" not in {tool["function"]["name"] for tool in runner.tools}
    assert "uts_read" not in runner._allowed
    assert runner._rejection("uts_read") == error_codes.TOOL_DISABLED
