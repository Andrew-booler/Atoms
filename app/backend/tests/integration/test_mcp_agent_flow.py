"""Phase 6：MCP 只读闭环接口集成测试（真实 PostgreSQL schema + 假 MCP transport）。

覆盖：MCP 工具进入 function-calling、循环调用与结果回注、单请求 client 复用与关闭、
用户级禁用别名、开关关闭零连接、server 失败降级、工具失败回注。
零真实网络、零真实 AI、零真实子进程。
"""

import json

from sqlalchemy import text

from core import error_codes
from schemas.aihub import GenTxtResponse, ToolCall
from services import mcp_client, studio_ai, studio_output, tool_executor
from testing import studio_app as host

API = "/api/v1/studio"
TOOL_FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
SERVER_NAME = "demo"
ALIAS = "mcp__demo__search"
PLAN_JSON = json.dumps(
    {
        "summary": "生成任务看板",
        "steps": [{"title": "搭建列表", "detail": "实现可增删的任务列表"}],
        "files": [{"path": "index.html", "purpose": "单文件应用"}],
    },
    ensure_ascii=False,
)
SERVERS_JSON = json.dumps(
    [
        {
            "name": SERVER_NAME,
            "command": "python",
            "args": ["-m", "demo_server"],
            "sandbox": {"image": "alpine:3.20"},
            "allowed_tools": ["search"],
        }
    ]
)


class _FakeMCPClient:
    """假 MCP client：替代 StdioMCPClient，记录实例与调用，验证复用与关闭。"""

    instances = []

    def __init__(self, config):
        self.config = config
        self.calls = []
        self.list_count = 0
        self.closed = False
        _FakeMCPClient.instances.append(self)

    async def list_tools(self):
        self.list_count += 1
        return [
            mcp_client.MCPRemoteTool(
                name="search",
                description="检索资料",
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            )
        ]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return {
            "server": self.config.name,
            "tool": name,
            "text": "命中资料",
            "truncated": False,
            "content_items": 1,
        }

    async def aclose(self):
        self.closed = True


class _FailingListClient(_FakeMCPClient):
    async def list_tools(self):
        raise RuntimeError("server 启动失败")


class _FailingCallClient(_FakeMCPClient):
    async def call_tool(self, name, arguments):
        raise mcp_client.MCPCallError(error_codes.TOOL_TIMEOUT)


class _FakeService:
    """第一轮请求 MCP 工具，第二轮给出最终计划；记录全部请求用于断言。"""

    def __init__(self, tool_name: str = ALIAS, arguments: str = '{"query": "x"}'):
        self.requests = []
        self._tool_name = tool_name
        self._arguments = arguments

    async def gentxt(self, request, *, timeout=None):
        self.requests.append(request)
        if len(self.requests) == 1 and request.tools:
            return GenTxtResponse(
                content="",
                model=request.model,
                usage={"total_tokens": 12},
                tool_calls=[ToolCall(id="call-1", name=self._tool_name, arguments=self._arguments)],
            )
        return GenTxtResponse(content=PLAN_JSON, model=request.model, usage={"total_tokens": 8})


def _patch(monkeypatch, fake: _FakeService) -> None:
    monkeypatch.setattr(studio_ai, "AIHubService", lambda **kwargs: fake)
    monkeypatch.setattr(studio_output, "_provider", studio_output.RealOutputProvider())


def _enable_mcp(monkeypatch, client_cls=_FakeMCPClient) -> None:
    """打开工具框架与 MCP，并用假 client 替换 stdio 实现（零子进程）。"""
    _FakeMCPClient.instances.clear()
    monkeypatch.setenv(TOOL_FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    monkeypatch.delenv("APP_MULTI_AGENT_ENABLED", raising=False)
    monkeypatch.setenv(mcp_client.MCP_ENABLED_FLAG, "true")
    monkeypatch.setenv(mcp_client.MCP_SERVERS_FLAG, SERVERS_JSON)
    monkeypatch.setattr(mcp_client, "StdioMCPClient", client_cls)


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "MCP 项目", "description": ""})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _plan(client, project_id: int):
    return await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": "做一个任务看板"})


async def test_mcp_tool_enters_function_calling_and_reuses_client(client, monkeypatch):
    _enable_mcp(monkeypatch)
    fake = _FakeService()
    _patch(monkeypatch, fake)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text

    names = [tool["function"]["name"] for tool in fake.requests[0].tools]
    assert ALIAS in names
    second = fake.requests[1]
    tool_messages = [message for message in second.messages if message.role == "tool"]
    assert len(tool_messages) == 1
    payload = json.loads(tool_messages[0].content)
    assert payload["ok"] is True
    assert payload["tool"] == ALIAS
    assert payload["result"]["text"] == "命中资料"

    # 单请求：每个 server 只建一个 client，list 与 call 复用，请求结束后关闭。
    assert len(_FakeMCPClient.instances) == 1
    instance = _FakeMCPClient.instances[0]
    assert instance.list_count == 1
    assert instance.calls == [("search", {"query": "x"})]
    assert instance.closed is True


async def test_mcp_tool_failure_is_reinjected(client, monkeypatch):
    _enable_mcp(monkeypatch, _FailingCallClient)
    fake = _FakeService()
    _patch(monkeypatch, fake)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text

    tool_messages = [message for message in fake.requests[1].messages if message.role == "tool"]
    payload = json.loads(tool_messages[0].content)
    assert payload["ok"] is False
    assert payload["error"] == error_codes.TOOL_TIMEOUT
    assert payload["message"] == error_codes.ERROR_MESSAGES[error_codes.TOOL_TIMEOUT]
    assert _FailingCallClient.instances[0].closed is True


async def test_user_disabled_alias_is_not_exposed(client, monkeypatch, test_user_id):
    _enable_mcp(monkeypatch)
    fake = _FakeService()
    _patch(monkeypatch, fake)
    project_id = await _create_project(client)
    async with host.engine.begin() as connection:
        await connection.execute(
            text(
                f'INSERT INTO "{host.SCHEMA}".user_tool_settings '
                "(user_id, tool_key, enabled, created_at, updated_at) "
                "VALUES (:user_id, :tool_key, false, now(), now())"
            ),
            {"user_id": test_user_id, "tool_key": ALIAS},
        )

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text

    names = [tool["function"]["name"] for tool in fake.requests[0].tools]
    assert ALIAS not in names
    # 被禁用的别名不暴露，也不会触发任何 MCP 连接。
    assert all(not instance.calls for instance in _FakeMCPClient.instances)


async def test_mcp_switch_off_makes_zero_connections(client, monkeypatch):
    _enable_mcp(monkeypatch)
    monkeypatch.delenv(mcp_client.MCP_ENABLED_FLAG, raising=False)

    def _forbidden(_config):
        raise AssertionError("MCP 开关关闭时不得创建 client")

    monkeypatch.setattr(mcp_client, "StdioMCPClient", _forbidden)
    fake = _FakeService()
    _patch(monkeypatch, fake)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text
    names = [tool["function"]["name"] for tool in fake.requests[0].tools]
    assert ALIAS not in names


async def test_mcp_server_failure_degrades_without_breaking_plan(client, monkeypatch):
    _enable_mcp(monkeypatch, _FailingListClient)
    fake = _FakeService()
    _patch(monkeypatch, fake)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text
    assert response.json()["plan"]["summary"] == "生成任务看板"

    names = [tool["function"]["name"] for tool in fake.requests[0].tools]
    assert ALIAS not in names
    assert _FailingListClient.instances[0].closed is True
