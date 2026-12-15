"""Phase 6 第三块：Agent 只读工具 function-calling 单元测试（零真实 AI）。

覆盖：schema 暴露、开关等价、权限/存在性校验、结果脱敏与裁剪、轮数与 token 预算、
上下文回注与摘要。所有工具执行均由替身或轻量注册工具完成，不发网络请求。
"""
import json

import pytest

from core import error_codes
from core.exceptions import AppError
from schemas.aihub import ChatMessage, ToolCall
from services import agent_tool_calling, tool_executor, tool_registry
from services.tool_executor import PROJECT_READ, ToolExecution
from services.tool_registry import ToolInput, ToolSpec, register_tool, unregister_tool

FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
_REGISTERED = []


class _LimitInput(ToolInput):
    limit: int = 5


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
            input_model=_LimitInput,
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


async def _no_disabled(_user_id: str) -> frozenset:
    """单测替身：默认所有工具启用，等价于用户没有任何覆盖记录。"""
    return frozenset()


def _runner(**kwargs) -> agent_tool_calling.ToolLoopRunner:
    return agent_tool_calling.ToolLoopRunner(
        user_id="u1", project_id=7, settings_loader=_no_disabled, **kwargs
    )


async def test_runner_requires_session_or_loader(monkeypatch):
    """生产路径（无 db）构造后执行必须报错，不能静默放行全部工具。"""
    monkeypatch.setenv(FLAG, "true")
    _register("tc_read")

    runner = agent_tool_calling.ToolLoopRunner(user_id="u1", project_id=7)
    with pytest.raises(RuntimeError):
        await runner.run(
            [ChatMessage(role="user", content="hi")],
            lambda _messages, _tools: None,  # type: ignore[arg-type,return-value]
        )


async def test_runner_loads_user_disabled_via_loader(monkeypatch):
    """settings_loader 返回的禁用集合在首次执行时生效：全部关闭即退回无工具往返。"""
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    _register("tc_read")

    async def loader(_user_id: str) -> frozenset:
        # 关闭当前全部可用工具（可能同时注册了真实内置工具）。
        return frozenset(spec.name for spec in agent_tool_calling.exposed_tools())

    runner = agent_tool_calling.ToolLoopRunner(
        user_id="u1", project_id=7, settings_loader=loader
    )
    calls = []

    async def complete(_messages, tools):
        calls.append(tools)
        return agent_tool_calling.ToolTurn(content="ok")

    assert await runner.run([ChatMessage(role="user", content="hi")], complete) == "ok"
    assert calls == [None]
    assert "tc_read" not in runner._allowed


def test_exposes_only_enabled_read_builtin_tools(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    _register("tc_read")
    _register("tc_write", operation=tool_registry.TOOL_OPERATION_WRITE)
    _register("tc_mcp", source=tool_registry.TOOL_SOURCE_MCP)

    definitions = {
        item["function"]["name"]: item for item in agent_tool_calling.tool_definitions()
    }
    assert "tc_read" in definitions
    assert "tc_write" not in definitions
    assert "tc_mcp" not in definitions

    parameters = definitions["tc_read"]["function"]["parameters"]
    assert parameters["type"] == "object"
    assert parameters["additionalProperties"] is False
    assert "limit" in parameters["properties"]
    # 内部模型类名不暴露给模型。
    assert "title" not in json.dumps(parameters)
    assert definitions["tc_read"]["function"]["description"] == "测试工具"


def test_flag_off_exposes_nothing_and_runner_inactive(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    _register("tc_read")

    assert agent_tool_calling.tool_definitions() == []
    runner = _runner()
    assert runner.active is False
    assert runner.tools == []


def test_runner_rejects_unknown_disabled_and_write_tools(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(tool_executor.TOOL_DISABLED_FLAG, "tc_disabled")
    _register("tc_read")
    _register("tc_disabled")
    _register("tc_write", operation=tool_registry.TOOL_OPERATION_WRITE)

    runner = _runner()
    # 只读、已启用、内置工具才进入可执行集合。
    assert "tc_read" in runner._allowed
    assert "tc_write" not in runner._allowed
    assert "tc_disabled" not in runner._allowed
    for name, expected in (
        ("not-exists", error_codes.TOOL_NOT_FOUND),
        ("tc_disabled", error_codes.TOOL_DISABLED),
        ("tc_write", error_codes.TOOL_CONFIRMATION_REQUIRED),
    ):
        assert runner._rejection(name) == expected


async def test_runner_executes_reinjects_and_redacts(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    _register("tc_read")
    executed = []

    async def fake_execute(name, *, context, permissions, raw_input=None, **kwargs):
        executed.append((name, raw_input, context.user_id, context.project_id, kwargs))
        return ToolExecution(
            name=name,
            output={"name": "演示项目", "token": "sk-secret", "limit": raw_input["limit"]},
            duration_ms=1,
        )

    monkeypatch.setattr(tool_executor, "execute_tool", fake_execute)
    runner = _runner(rounds=2, tokens=1000)
    turns = []

    async def complete(messages, tools):
        turns.append((list(messages), tools))
        if len(turns) == 1:
            assert tools is not None
            assert "tc_read" in {tool["function"]["name"] for tool in tools}
            return agent_tool_calling.ToolTurn(
                tool_calls=(ToolCall(id="c1", name="tc_read", arguments='{"limit": 3}'),),
                total_tokens=10,
            )
        # 第二轮必须带工具结果，且不再重复注入工具之外的内容。
        assert any(message.role == "tool" for message in messages)
        return agent_tool_calling.ToolTurn(content="最终结果", total_tokens=10)

    text = await runner.run([ChatMessage(role="user", content="hi")], complete, stage="plan")

    assert text == "最终结果"
    assert executed == [("tc_read", {"limit": 3}, "u1", 7, {"for_generation": True})]
    tool_messages = [message for message in turns[1][0] if message.role == "tool"]
    assert tool_messages[0].tool_call_id == "c1"
    payload = json.loads(tool_messages[0].content)
    assert payload["ok"] is True
    assert payload["result"]["name"] == "演示项目"
    assert payload["result"]["token"] == "[已隐藏]"
    assert runner.summary() == {
        "rounds": 1,
        "calls": 1,
        "tools": ["tc_read"],
        "errors": [],
        "stop_reason": None,
    }


async def test_invalid_arguments_return_input_error(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    _register("tc_read")
    runner = _runner()

    async def _must_not_execute(*args, **kwargs):
        raise AssertionError("参数非法时不得执行工具")

    monkeypatch.setattr(tool_executor, "execute_tool", _must_not_execute)
    payload = await runner._invoke(ToolCall(id="c1", name="tc_read", arguments="{bad"))

    assert payload["ok"] is False
    assert payload["error"] == error_codes.TOOL_INPUT_INVALID


async def test_max_rounds_returns_explicit_error(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    _register("tc_read")

    async def fake_execute(name, **kwargs):
        return ToolExecution(name=name, output={"ok": True}, duration_ms=1)

    monkeypatch.setattr(tool_executor, "execute_tool", fake_execute)
    runner = _runner(rounds=1, tokens=1000)

    async def complete(messages, tools):
        return agent_tool_calling.ToolTurn(
            tool_calls=(ToolCall(id="c1", name="tc_read", arguments="{}"),),
            total_tokens=1,
        )

    with pytest.raises(AppError) as excinfo:
        await runner.run([ChatMessage(role="user", content="hi")], complete, stage="plan")
    assert excinfo.value.code == error_codes.TOOL_MAX_ROUNDS_EXCEEDED
    assert runner.summary()["stop_reason"] == "max_rounds"


async def test_token_budget_returns_explicit_error(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    _register("tc_read")
    runner = _runner(rounds=3, tokens=5)

    async def complete(messages, tools):
        return agent_tool_calling.ToolTurn(
            tool_calls=(ToolCall(id="c1", name="tc_read", arguments="{}"),),
            total_tokens=50,
        )

    with pytest.raises(AppError) as excinfo:
        await runner.run([ChatMessage(role="user", content="hi")], complete, stage="plan")
    assert excinfo.value.code == error_codes.TOOL_BUDGET_EXCEEDED
    assert runner.summary()["stop_reason"] == "token_budget"


async def test_oversized_result_is_truncated(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    _register("tc_read")

    async def fake_execute(name, **kwargs):
        return ToolExecution(name=name, output={"html": "x" * 20000}, duration_ms=1)

    monkeypatch.setattr(tool_executor, "execute_tool", fake_execute)
    runner = _runner(rounds=1, tokens=1000, result_tokens=50)

    payload = await runner._invoke(ToolCall(id="c1", name="tc_read", arguments="{}"))
    assert payload["ok"] is True
    assert payload["result"]["truncated"] is True
    assert "x" * 2000 not in json.dumps(payload, ensure_ascii=False)
