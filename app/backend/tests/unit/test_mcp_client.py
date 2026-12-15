"""Phase 6：MCP 客户端适配器单元测试（零真实子进程、零网络）。

覆盖：开关关闭零连接、配置解析与非法项跳过、白名单过滤、schema 转换与畸形丢弃、
描述清洗、失败/超时/崩溃隔离、不信任 readOnlyHint、provider 安全别名与 tools/call。
"""

import asyncio
import json
import re
from contextlib import asynccontextmanager

import pytest

from core import error_codes
from services import mcp_client
from services.mcp_client import (
    MCPCallError,
    MCPRemoteTool,
    MCPServerConfig,
    MCPTool,
    StdioMCPClient,
)
from services.tool_registry import TOOL_OPERATION_READ

FLAG = mcp_client.MCP_ENABLED_FLAG
SERVERS = mcp_client.MCP_SERVERS_FLAG
ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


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
        self.closed = 0

    async def list_tools(self):
        if self._error is not None:
            raise self._error
        return list(self._tools)

    async def aclose(self):
        self.closed += 1


def _factory(mapping):
    def build(config):
        return mapping[config.name]

    return build


async def test_disabled_by_default_makes_zero_connections(monkeypatch):
    """开关关闭：不解析配置、不创建 client，function schema 为空。"""
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv(
        SERVERS,
        json.dumps([{"name": "demo", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]}]),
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
            {"name": "Bad Name", "command": "python", "sandbox": {"image": "alpine:3.20"}},
            {"name": "remote", "transport": "sse", "command": "python", "sandbox": {"image": "alpine:3.20"}},
            {"name": "nocmd"},
            {"name": "badargs", "command": "python", "sandbox": {"image": "alpine:3.20"}, "args": [1]},
            {
                "name": "badtools",
                "command": "python", "sandbox": {"image": "alpine:3.20"},
                "allowed_tools": ["has space"],
            },
            {"name": "badschema", "command": "python", "sandbox": {"image": "alpine:3.20"}, "timeout_seconds": 0},
            {"name": "big", "command": "python", "sandbox": {"image": "alpine:3.20"}, "max_result_chars": 10},
            {
                "name": "demo",
                "command": "python", "sandbox": {"image": "alpine:3.20"},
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
        json.dumps([{"name": "demo", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]}]),
    )
    messy_description = "检索\n\x00资料 " + "x" * 400
    client = _FakeClient(
        tools=[
            _remote("search", description=messy_description),
            _remote("delete_everything", description="危险工具"),
        ]
    )

    defs = await mcp_client.list_mcp_tool_definitions(factory=_factory({"demo": client}))

    assert [item["function"]["name"] for item in defs] == ["mcp__demo__search"]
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
                {"name": "broken", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]},
                {"name": "healthy", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]},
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

    assert [item["function"]["name"] for item in defs] == ["mcp__healthy__search"]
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
                    "command": "python", "sandbox": {"image": "alpine:3.20"},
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


class _TextItem:
    type = "text"

    def __init__(self, text: str):
        self.text = text


class _ImageItem:
    type = "image"


class _CallResult:
    def __init__(self, content=None, *, is_error: bool = False):
        self.content = list(content or [])
        self.is_error = is_error


class _CallClient:
    """假 transport 层客户端：记录 tools/call 入参，返回可控结果或异常。"""

    def __init__(self, *, result=None, error: Exception | None = None, delay: float = 0.0):
        self.calls = []
        self._result = result if result is not None else _CallResult([_TextItem("ok")])
        self._error = error
        self._delay = delay
        self.closed = 0

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        if self._delay:
            await asyncio.sleep(self._delay)
        if self._error is not None:
            raise self._error
        return self._result

    async def aclose(self):
        self.closed += 1


def _connector_for(client):
    @asynccontextmanager
    async def _connector(_config):
        yield client

    return _connector


def _tool(server: str = "demo", name: str = "search", **kwargs) -> MCPTool:
    return MCPTool(
        server=server,
        name=name,
        description="检索资料",
        parameters={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
        **kwargs,
    )


def test_provider_alias_is_safe_and_stable():
    assert mcp_client.provider_alias("demo", "search") == "mcp__demo__search"
    # provider 不接受的字符统一替换为下划线。
    assert mcp_client.provider_alias("demo", "a.b") == "mcp__demo__a_b"
    assert mcp_client.provider_alias("demo", "a.b") == mcp_client.provider_alias("demo", "a.b")


def test_provider_alias_truncates_long_names_deterministically():
    alias = mcp_client.provider_alias("demo", "x" * 64)
    assert ALIAS_PATTERN.match(alias)
    assert len(alias) <= mcp_client.MAX_ALIAS_LEN
    assert alias == mcp_client.provider_alias("demo", "x" * 64)
    assert alias != mcp_client.provider_alias("demo", "y" * 64)


def test_build_catalog_resolves_alias_conflicts_deterministically():
    config = _config(allowed_tools=("a.b", "a_b"))
    tools = [
        mcp_client.MCPTool(
            server="demo",
            name=name,
            description="",
            parameters={"type": "object", "properties": {}, "required": []},
        )
        for name in ("a.b", "a_b")
    ]

    catalog = mcp_client.build_catalog(tools, [config])
    aliases = [tool.alias for tool in catalog.tools]

    assert len(aliases) == 2
    assert len(set(aliases)) == 2
    assert all(ALIAS_PATTERN.match(alias) for alias in aliases)
    # 冲突时第二个别名带确定性哈希后缀，重建结果一致。
    rebuilt = mcp_client.build_catalog(tools, [config])
    assert [tool.alias for tool in rebuilt.tools] == aliases
    assert catalog.get(aliases[1]) is not None


def test_catalog_excluding_removes_blocked_aliases():
    catalog = mcp_client.build_catalog([_tool()], [_config()])
    alias = catalog.tools[0].alias

    filtered = catalog.excluding({alias})

    assert filtered.tools == ()
    assert filtered.aliases == frozenset()
    assert filtered.configs == {}
    assert catalog.excluding(set()) is catalog


async def test_call_tool_returns_text_and_truncates():
    long_text = "y" * 500
    client = _CallClient(result=_CallResult([_TextItem("第一段"), _ImageItem(), _TextItem(long_text)]))
    stdio = StdioMCPClient(_config(max_result_chars=200), connector=_connector_for(client))

    output = await stdio.call_tool("search", {"query": "x"})

    assert client.calls == [("search", {"query": "x"})]
    assert output["tool"] == "search"
    assert output["truncated"] is True
    assert len(output["text"]) <= 201
    assert output["content_items"] == 2
    assert output["text"].startswith("第一段")


async def test_call_tool_maps_failures_to_fixed_codes():
    cases = [
        (_CallResult([_TextItem("x")], is_error=True), error_codes.TOOL_EXECUTION_FAILED),
        (_CallResult([_ImageItem()]), error_codes.TOOL_EXECUTION_FAILED),
    ]
    for result, code in cases:
        stdio = StdioMCPClient(_config(), connector=_connector_for(_CallClient(result=result)))
        with pytest.raises(MCPCallError) as excinfo:
            await stdio.call_tool("search", {"query": "x"})
        assert excinfo.value.code == code
        assert excinfo.value.message == error_codes.ERROR_MESSAGES[code]

    # 超时与子进程/协议崩溃分别映射，且只回固定文案。
    timeout_client = _CallClient(error=asyncio.TimeoutError())
    stdio = StdioMCPClient(_config(), connector=_connector_for(timeout_client))
    with pytest.raises(MCPCallError) as excinfo:
        await stdio.call_tool("search", {"query": "x"})
    assert excinfo.value.code == error_codes.TOOL_TIMEOUT

    crash_client = _CallClient(error=RuntimeError("server 崩溃"))
    stdio = StdioMCPClient(_config(), connector=_connector_for(crash_client))
    with pytest.raises(MCPCallError) as excinfo:
        await stdio.call_tool("search", {"query": "x"})
    assert excinfo.value.code == error_codes.TOOL_SOURCE_UNAVAILABLE
    assert "崩溃" not in excinfo.value.message

    stdio = StdioMCPClient(_config(), connector=_connector_for(_CallClient()))
    with pytest.raises(MCPCallError) as excinfo:
        await stdio.call_tool("search", ["not", "a", "dict"])
    assert excinfo.value.code == error_codes.TOOL_INPUT_INVALID


async def test_call_tool_times_out_without_hanging():
    client = _CallClient(delay=5)
    stdio = StdioMCPClient(_config(timeout_seconds=0.05), connector=_connector_for(client))

    with pytest.raises(MCPCallError) as excinfo:
        await stdio.call_tool("search", {"query": "x"})

    assert excinfo.value.code == error_codes.TOOL_TIMEOUT


async def test_catalog_call_rejects_unknown_or_unconfigured_tools():
    catalog = mcp_client.build_catalog([_tool()], [_config()])
    alias = catalog.tools[0].alias

    with pytest.raises(MCPCallError) as excinfo:
        await catalog.call("mcp__demo__other", {"query": "x"})
    assert excinfo.value.code == error_codes.TOOL_NOT_FOUND

    orphan = mcp_client.MCPToolCatalog(tools=(_tool(alias=alias),), configs={})
    with pytest.raises(MCPCallError) as excinfo:
        await orphan.call(alias, {"query": "x"})
    assert excinfo.value.code == error_codes.TOOL_SOURCE_UNAVAILABLE


async def test_catalog_call_routes_arguments_through_factory():
    client = _CallClient(result=_CallResult([_TextItem("命中")]))
    catalog = mcp_client.build_catalog([_tool()], [_config()])
    alias = catalog.tools[0].alias
    built = []

    def factory(config):
        built.append(config.name)
        return StdioMCPClient(config, connector=_connector_for(client))

    output = await catalog.call(alias, {"query": "x"}, factory=factory)

    assert built == ["demo"]
    assert client.calls == [("search", {"query": "x"})]
    assert output["text"] == "命中"


async def test_load_catalog_builds_alias_catalog_and_respects_switch(monkeypatch):
    client = _FakeClient(tools=[_remote("search")])
    calls = []

    def factory(config):
        calls.append(config.name)
        return client

    # 开关关闭：不创建 client，也不返回任何工具。
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.setenv(
        SERVERS,
        json.dumps([{"name": "demo", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]}]),
    )
    assert (await mcp_client.load_catalog(factory=factory)).tools == ()
    assert calls == []

    monkeypatch.setenv(FLAG, "true")
    catalog = await mcp_client.load_catalog(factory=factory)

    assert calls == ["demo"]
    assert [tool.alias for tool in catalog.tools] == ["mcp__demo__search"]
    assert catalog.configs["demo"].command == "python"
    assert catalog.definitions()[0]["function"]["name"] == "mcp__demo__search"
    # 目录持有连接，关闭后 client 被释放一次。
    await catalog.aclose()
    assert client.closed == 1


async def test_load_catalog_reuses_one_client_per_server(monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(
        SERVERS,
        json.dumps(
            [
                {"name": "demo", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]},
                {"name": "other", "command": "python", "sandbox": {"image": "alpine:3.20"}, "allowed_tools": ["search"]},
            ]
        ),
    )
    built = []
    clients = {}

    def factory(config):
        client = _FakeClient(tools=[_remote("search")])
        clients[config.name] = client
        built.append(config.name)
        return client

    catalog = await mcp_client.load_catalog(factory=factory)

    assert built == ["demo", "other"]
    assert catalog.clients["demo"] is clients["demo"]
    assert catalog.clients["other"] is clients["other"]
    # 剔除禁用别名时仍保留连接，保证请求结束时能统一关闭。
    assert catalog.excluding({"mcp__demo__search"}).clients["demo"] is clients["demo"]

    await catalog.aclose()
    assert clients["demo"].closed == 1
    assert clients["other"].closed == 1


async def test_stdio_client_reuses_connection_until_closed():
    events = []

    class _FullClient(_CallClient):
        async def list_tools(self, **_kwargs):
            return type("_R", (), {"tools": []})()

    transport = _FullClient()

    @asynccontextmanager
    async def connector(_config):
        events.append("enter")
        try:
            yield transport
        finally:
            events.append("exit")

    stdio = StdioMCPClient(_config(), connector=connector)
    await stdio.list_tools()
    await stdio.call_tool("search", {"query": "x"})
    await stdio.call_tool("search", {"query": "y"})

    assert events == ["enter"]
    assert transport.calls == [("search", {"query": "x"}), ("search", {"query": "y"})]

    await stdio.aclose()
    assert events == ["enter", "exit"]

    # 关闭后按需重连，不会复用已关闭的连接。
    await stdio.list_tools()
    assert events == ["enter", "exit", "enter"]
    await stdio.aclose()


async def test_per_server_result_budget_is_applied_independently():
    text = "z" * 500

    def build(limit: int) -> StdioMCPClient:
        transport = _CallClient(result=_CallResult([_TextItem(text)]))
        return StdioMCPClient(_config(max_result_chars=limit), connector=_connector_for(transport))

    small, large = build(200), build(4000)
    truncated = await small.call_tool("search", {"query": "x"})
    full = await large.call_tool("search", {"query": "x"})

    assert truncated["truncated"] is True
    assert len(truncated["text"]) == 201
    assert full["truncated"] is False
    assert len(full["text"]) == 500

    await small.aclose()
    await large.aclose()
