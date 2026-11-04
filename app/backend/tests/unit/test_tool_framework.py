"""Phase 6：工具注册表与执行框架单元测试（零真实外部调用）。"""
import asyncio

import pytest

from core import error_codes
from core.exceptions import AppError, NotFoundError, ValidationError
from services import builtin_tools, tool_executor, tool_registry
from services.tool_executor import PROJECT_READ, ToolContext
from services.tool_registry import ToolInput, ToolSpec, register_tool, unregister_tool


def test_builtin_tools_are_registered_and_valid(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    builtin_tools.register_builtin_tools()

    names = [spec.name for spec in tool_registry.list_tools(tool_registry.TOOL_SOURCE_BUILTIN)]
    assert names == ["artifact_digest", "project_overview", "security_scan", "version_history"]
    assert tool_registry.validate_registry() == []
    assert all(spec.project_scoped for spec in tool_registry.list_tools())


def test_disabled_framework_lists_no_tools(monkeypatch):
    monkeypatch.delenv(tool_executor.TOOL_FRAMEWORK_FLAG, raising=False)
    assert tool_executor.is_tool_framework_enabled() is False
    assert tool_executor.list_available_tools() == []


def test_unknown_tool_returns_none():
    assert tool_registry.get_tool("not-exists") is None


class _AddInput(ToolInput):
    a: int
    b: int = 1


async def _add(ctx: ToolContext, payload: _AddInput) -> dict:
    return {"sum": payload.a + payload.b, "user": ctx.user_id}


async def _slow(ctx: ToolContext, payload: _AddInput) -> dict:
    await asyncio.sleep(1.0)
    return {"sum": payload.a}


async def _boom(ctx: ToolContext, payload: _AddInput) -> dict:
    raise RuntimeError("boom")


async def _missing_project(ctx: ToolContext, payload: _AddInput) -> dict:
    raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)


def _register(
    name: str,
    handler,
    *,
    project_scoped: bool = False,
    timeout: float = 5.0,
    source: str = tool_registry.TOOL_SOURCE_BUILTIN,
    operation: str = tool_registry.TOOL_OPERATION_READ,
) -> None:
    unregister_tool(name)
    register_tool(
        ToolSpec(
            name=name,
            description="测试工具",
            source=source,
            permission=PROJECT_READ,
            project_scoped=project_scoped,
            input_model=_AddInput,
            handler=handler,
            operation=operation,
            timeout_seconds=timeout,
        )
    )


def _context(project_id: int | None = 1) -> ToolContext:
    return ToolContext(db=None, user_id="u1", project_id=project_id)  # type: ignore[arg-type]


async def test_execute_success_records_duration(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_add", _add)
    try:
        result = await tool_executor.execute_tool(
            "test_add",
            context=_context(),
            permissions=frozenset({PROJECT_READ}),
            raw_input={"a": 2},
        )
        assert result.output == {"sum": 3, "user": "u1"}
        assert result.duration_ms >= 0
    finally:
        unregister_tool("test_add")


async def test_disabled_framework_cannot_execute(monkeypatch):
    monkeypatch.delenv(tool_executor.TOOL_FRAMEWORK_FLAG, raising=False)
    _register("test_add", _add)
    try:
        with pytest.raises(NotFoundError) as excinfo:
            await tool_executor.execute_tool(
                "test_add", context=_context(), permissions=frozenset({PROJECT_READ})
            )
        assert excinfo.value.code == error_codes.TOOL_NOT_FOUND
    finally:
        unregister_tool("test_add")


async def test_unknown_tool_and_permission_denied(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    with pytest.raises(NotFoundError) as excinfo:
        await tool_executor.execute_tool(
            "not-exists", context=_context(), permissions=frozenset()
        )
    assert excinfo.value.code == error_codes.TOOL_NOT_FOUND

    _register("test_add", _add)
    try:
        with pytest.raises(AppError) as excinfo:
            await tool_executor.execute_tool(
                "test_add", context=_context(), permissions=frozenset()
            )
        assert excinfo.value.code == error_codes.TOOL_PERMISSION_DENIED
        assert excinfo.value.http_status == 403
    finally:
        unregister_tool("test_add")


async def test_project_scoped_tool_requires_project(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_add", _add, project_scoped=True)
    try:
        with pytest.raises(AppError) as excinfo:
            await tool_executor.execute_tool(
                "test_add",
                context=_context(project_id=None),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo.value.code == error_codes.TOOL_PERMISSION_DENIED
        assert (excinfo.value.details or {}).get("reason") == "missing_project"
    finally:
        unregister_tool("test_add")


async def test_invalid_input_maps_to_tool_input_invalid(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_add", _add)
    try:
        with pytest.raises(ValidationError) as excinfo:
            await tool_executor.execute_tool(
                "test_add",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": "not-int"},
            )
        assert excinfo.value.code == error_codes.TOOL_INPUT_INVALID
    finally:
        unregister_tool("test_add")


async def test_timeout_maps_to_tool_timeout(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_slow", _slow, timeout=0.05)
    try:
        with pytest.raises(AppError) as excinfo:
            await tool_executor.execute_tool(
                "test_slow",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo.value.code == error_codes.TOOL_TIMEOUT
        assert excinfo.value.http_status == 504
    finally:
        unregister_tool("test_slow")


async def test_handler_error_is_wrapped_and_app_error_passes_through(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_boom", _boom)
    _register("test_missing", _missing_project)
    try:
        with pytest.raises(AppError) as excinfo:
            await tool_executor.execute_tool(
                "test_boom",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo.value.code == error_codes.TOOL_EXECUTION_FAILED

        with pytest.raises(NotFoundError) as excinfo2:
            await tool_executor.execute_tool(
                "test_missing",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo2.value.code == error_codes.RESOURCE_NOT_FOUND
    finally:
        unregister_tool("test_boom")
        unregister_tool("test_missing")


def test_register_rejects_duplicate_and_sync_handler():
    spec = ToolSpec(
        name="test_dup",
        description="dup",
        source=tool_registry.TOOL_SOURCE_BUILTIN,
        permission=PROJECT_READ,
        project_scoped=False,
        input_model=_AddInput,
        handler=_add,
    )
    register_tool(spec)
    try:
        with pytest.raises(ValueError):
            register_tool(spec)
    finally:
        unregister_tool("test_dup")

    with pytest.raises(ValueError):
        register_tool(
            ToolSpec(
                name="test_sync",
                description="sync",
                source=tool_registry.TOOL_SOURCE_BUILTIN,
                permission=PROJECT_READ,
                project_scoped=False,
                input_model=_AddInput,
                handler=lambda ctx, payload: {},  # type: ignore[arg-type]
            )
        )


async def test_disabled_tool_is_hidden_and_rejected(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    monkeypatch.setenv(tool_executor.TOOL_DISABLED_FLAG, "test_add")
    _register("test_add", _add)
    try:
        assert tool_executor.list_available_tools() == [
            spec
            for spec in tool_registry.list_tools()
            if spec.name != "test_add"
        ]
        with pytest.raises(NotFoundError) as excinfo:
            await tool_executor.execute_tool(
                "test_add",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo.value.code == error_codes.TOOL_DISABLED
    finally:
        unregister_tool("test_add")


async def test_write_tool_requires_explicit_confirmation(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_write", _add, operation=tool_registry.TOOL_OPERATION_WRITE)
    try:
        with pytest.raises(AppError) as excinfo:
            await tool_executor.execute_tool(
                "test_write",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo.value.code == error_codes.TOOL_CONFIRMATION_REQUIRED
        assert excinfo.value.http_status == 409
        assert (excinfo.value.details or {}).get("reason") == "missing_confirmation"

        # 生成链路即使误传 confirmed 也不允许静默执行写工具。
        with pytest.raises(AppError) as excinfo2:
            await tool_executor.execute_tool(
                "test_write",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
                confirmed=True,
                for_generation=True,
            )
        assert excinfo2.value.code == error_codes.TOOL_CONFIRMATION_REQUIRED
        assert (excinfo2.value.details or {}).get("reason") == "generation"

        result = await tool_executor.execute_tool(
            "test_write",
            context=_context(),
            permissions=frozenset({PROJECT_READ}),
            raw_input={"a": 1},
            confirmed=True,
        )
        assert result.output["sum"] == 2
    finally:
        unregister_tool("test_write")


async def test_mcp_tool_is_listed_but_unavailable(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    _register("test_mcp", _add, source=tool_registry.TOOL_SOURCE_MCP)
    try:
        specs = {spec.name: spec for spec in tool_executor.list_available_tools()}
        assert "test_mcp" in specs
        assert tool_executor.is_tool_available(specs["test_mcp"]) is False

        with pytest.raises(AppError) as excinfo:
            await tool_executor.execute_tool(
                "test_mcp",
                context=_context(),
                permissions=frozenset({PROJECT_READ}),
                raw_input={"a": 1},
            )
        assert excinfo.value.code == error_codes.TOOL_SOURCE_UNAVAILABLE
        assert excinfo.value.http_status == 503
    finally:
        unregister_tool("test_mcp")


async def test_tool_concurrency_limit(monkeypatch):
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    monkeypatch.setenv(tool_executor.TOOL_CONCURRENCY_FLAG, "1")
    active = {"now": 0, "max": 0}

    async def tracked(ctx: ToolContext, payload: _AddInput) -> dict:
        active["now"] += 1
        active["max"] = max(active["max"], active["now"])
        await asyncio.sleep(0.05)
        active["now"] -= 1
        return {"sum": payload.a}

    _register("test_tracked", tracked, timeout=2.0)
    try:
        await asyncio.gather(
            *[
                tool_executor.execute_tool(
                    "test_tracked",
                    context=_context(),
                    permissions=frozenset({PROJECT_READ}),
                    raw_input={"a": index},
                )
                for index in range(3)
            ]
        )
        assert active["max"] == 1
    finally:
        unregister_tool("test_tracked")


async def test_register_rejects_invalid_operation():
    with pytest.raises(ValueError):
        register_tool(
            ToolSpec(
                name="test_bad_operation",
                description="bad",
                source=tool_registry.TOOL_SOURCE_BUILTIN,
                permission=PROJECT_READ,
                project_scoped=False,
                input_model=_AddInput,
                handler=_add,
                operation="delete",
            )
        )
