"""Phase 6 第五块：MCP 客户端适配器单元测试（零真实子进程、零网络）。

覆盖：开关关闭零连接、配置解析与非法项跳过、白名单过滤、schema 转换与畸形丢弃、
描述清洗、失败/超时/崩溃隔离、不信任 readOnlyHint。
"""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from services import mcp_client
from services.mcp_client import MCPRemoteTool, MCPServerConfig, StdioMCPClient
from services.tool_registry import TOOL_OPERATION_READ

FLAG = mcp_client.MCP_ENABLED_FLAG
SERVERS = mcp_client.MCP_SERVERS_FLAG


def _config(**kwargs) -> MCPServerConfig:
    defaults = dict(
        name="demo",
        command="python",
        args=("-m", "demo_server"),
        allowed_tools=("search",),
    )
    defaults.update(kwargs)
    return MCPServerConfig(**defaults)


def _remote(name: str = "search", **kwargs) -> MCPRemoteTool:
    defaults = dict(
        name=name,
        description="检索资料",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    )
    defaults.update(kwargs)
    return MCPRemoteTool(**defaults)


class _FakeClient:
    def __init__(self, tools=(), error: Exception | None = None):
        self._tools = list(tools)
        self._error = error

    async def list_tools(self):
        if self._error is not None:
            raise self._error
        return list(self._tools)


def _factory(mapping):
    def build(config):
        return mapping[config.name]

    return build


async def test_disabled_by_default_makes_zero_connections(monkeypatch):
    """开关关闭：不解析配置、不创建 client，function schema 为空。"""
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv(
        SERVERS,
        json.dumps([{"name": "demo", "command": "python", "allowed_tools": ["search"]}]),
    )
    calls = []

    def factory(config):
        calls.append(config)
        raise AssertionError("开关关闭时不得创建 MCP client")

    assert mcp_client.is_mcp_enabled() is False
    assert mcp_client.server_configs() == []
    assert await mcp_client.list_mcp_tool_definitions(factory=factory) == []
    assert calls == []


async def test_enabled_without_servers_returns_empty(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv(SERVERS, raising=False)
    assert mcp_client.server_configs() == []
    assert await mcp_client.list_mcp_tool_definitions() == []


def test_parse_rejects_invalid_json_and_wrong_shape(caplog):
    with caplog.at_level("WARNING"):
        assert mcp_client.parse_server_configs("{not-json") == []
        assert mcp_client.parse_server_configs('{"name": "demo"}') == []
    assert "JSON" in caplog.text


def test_parse_skips_invalid_entries_and_duplicates():
    raw = json.dumps(
        [
            {"name": "Bad Name", "command": "python"},
            {"name": "remote", "transport": "sse", "command": "python"},
            {"name": "nocmd"},
            {"name": "badargs", "command": "python", "args": [1]},
            {
                "name": "badtools",
                "command": "python",
                "allowed_tools": ["has space"],
            },
            {"name": "badschema", "command": "python", "timeout_seconds": 0},
            {"name": "big", "command": "python", "max_result_chars": 10},
            {
                "name": "demo",
                "command": "python",
                "args": ["-m", "demo_server"],
                "allowed_tools": ["search"],
            },
            {"name": "demo", "command": "other"},
        ]
    )

    configs = mcp_client.parse_server_configs(raw)

    assert [config.name for config in configs] == ["demo"]
    assert configs[0].args == ("-m", "demo_server")
    assert configs[0].allowed_tools == ("search",)
    assert configs[0].timeout_seconds == mcp_client.DEFAULT_TIMEOUT_SECONDS
    assert configs[0].max_result_chars == mcp_client.DEFAULT_MAX_RESULT_CHARS


async def test_only_allowed_tools_become_function_schema(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(
        SERVERS,
        json.dumps([{"name": "demo", "command": "python", "allowed_tools": ["search"]}]),
    )
    messy_description = "检索\n\x00资料 " + "x" * 400
    client = _FakeClient(
        tools=[
            _remote("search", description=messy_description),
            _remote("delete_everything", description="危险工具"),
        ]
    )

    defs = await mcp_client.list_mcp_tool_definitions(factory=_factory({"demo": client}))

    assert [item["function"]["name"] for item in defs] == ["mcp:demo:search"]
    function = defs[0]["function"]
    parameters = function["parameters"]
    assert parameters["type"] == "object"
    assert parameters["additionalProperties"] is False
    assert parameters["required"] == ["query"]
    assert "query" in parameters["properties"]
    # 外部 schema 的 title 展示字段被去掉。
    assert "title" not in json.dumps(parameters)
    # 描述被清洗为单行且截断，不透出控制字符。
    assert "\x00" not in function["description"]
    assert "\n" not in function["description"]
    assert len(function["description"]) <= mcp_client.MAX_DESCRIPTION_CHARS + 1
    # 未授权工具不进入白名单，也不产生描述符。
    assert mcp_client.describe_tool(_config(), _remote("unknown_tool")) is None


def test_malformed_schema_is_dropped():
    config = _config()
    assert (
        mcp_client.describe_tool(
            config,
            _remote(input_schema={"type": "object", "properties": "not-a-dict"}),
        )
        is None
    )
    assert (
        mcp_client.describe_tool(
            config,
            _remote(input_schema={"type": "object", "properties": {}, "required": "query"}),
        )
        is None
    )
    tool = mcp_client.describe_tool(
        config,
        _remote(
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query", "missing", 7],
            }
        ),
    )
    assert tool is not None
    assert tool.parameters["required"] == ["query"]


def test_invalid_remote_tool_is_dropped():
    assert mcp_client._remote_tool(MCPRemoteTool(name="has space")) is None
    assert mcp_client._remote_tool(MCPRemoteTool(name="ok", input_schema={})) is not None
    assert mcp_client._remote_tool(object()) is None


def test_read_only_hint_is_recorded_but_not_trusted():
    """server 声称可写也按平台只读分类，暴露与否只由白名单决定。"""
    remote = _remote(read_only_hint=False)
    tool = mcp_client.describe_tool(_config(), remote)
    assert tool is not None
    assert tool.operation == TOOL_OPERATION_READ
    assert remote.read_only_hint is False


async def test_server_failure_is_isolated_and_logged(monkeypatch, caplog):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(
        SERVERS,
        json.dumps(
            [
                {"name": "broken", "command": "python", "allowed_tools": ["search"]},
                {"name": "healthy", "command": "python", "allowed_tools": ["search"]},
            ]
        ),
    )
    factory = _factory(
        {
            "broken": _FakeClient(error=RuntimeError("server 崩溃")),
            "healthy": _FakeClient(tools=[_remote("search")]),
        }
    )

    with caplog.at_level("WARNING"):
        defs = await mcp_client.list_mcp_tool_definitions(factory=factory)

    assert [item["function"]["name"] for item in defs] == ["mcp:healthy:search"]
    assert "broken" in caplog.text


@asynccontextmanager
async def _hanging_client(_config):
    class _Client:
        async def list_tools(self, **_kwargs):
            await asyncio.sleep(5)

    yield _Client()


async def test_timeout_is_logged_and_skipped(monkeypatch, caplog):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(
        SERVERS,
        json.dumps(
            [
                {
                    "name": "slow",
                    "command": "python",
                    "allowed_tools": ["search"],
                    "timeout_seconds": 0.05,
                }
            ]
        ),
    )

    client = StdioMCPClient(_config(timeout_seconds=0.05), connector=_hanging_client)
    with pytest.raises(TimeoutError):
        await client.list_tools()

    def factory(config):
        return StdioMCPClient(config, connector=_hanging_client)

    with caplog.at_level("WARNING"):
        defs = await mcp_client.list_mcp_tool_definitions(factory=factory)

    assert defs == []
    assert "slow" in caplog.text


async def test_stdio_client_maps_sdk_tools():
    """SDK 返回对象（input_schema / annotations）被正确映射为内部描述。"""

    class _Annotations:
        read_only_hint = True

    class _SdkTool:
        name = "search"
        description = "检索资料"
        input_schema = {"type": "object", "properties": {"query": {"type": "string"}}}
        annotations = _Annotations()

    class _Result:
        tools = [_SdkTool()]

    @asynccontextmanager
    async def _connector(_config):
        class _Client:
            async def list_tools(self, **_kwargs):
                return _Result()

        yield _Client()

    client = StdioMCPClient(_config(), connector=_connector)
    tools = await client.list_tools()

    assert len(tools) == 1
    assert tools[0].name == "search"
    assert tools[0].read_only_hint is True
    assert tools[0].input_schema["properties"] == {"query": {"type": "string"}}


async def test_collect_tools_tolerates_empty_listing():
    configs = [_config(), _config(name="empty", allowed_tools=())]
    tools = await mcp_client.collect_tools(
        configs,
        factory=_factory({"demo": _FakeClient(), "empty": _FakeClient()}),
    )
    assert tools == []
