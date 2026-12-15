"""Phase 6：写工具 approve → resume 接口集成测试（真实 PostgreSQL schema + 假 MCP）。

覆盖：模型请求写工具只生成 pending（不执行）、approve 返回可恢复阶段、resume 注入
已执行结果并阻断别名、点名阻断别名返回 TOOL_DISABLED、其他写工具生成新 pending、
已执行记录不重复执行、checkpoint 关闭零恢复、越权/过期/executing 行为。
零真实网络、零真实 AI、零真实子进程、零真实写操作。
"""

import json

from sqlalchemy import select, text

from core import error_codes
from schemas.aihub import GenTxtResponse, ToolCall
from services import mcp_client, studio_ai, studio_output, tool_executor, write_tool_confirmations
from testing import studio_app as host

API = "/api/v1/studio"
CONFIRM_API = "/api/v1/tool-confirmations"
CHECKPOINT_FLAG = "APP_STUDIO_CHECKPOINT_ENABLED"
WRITE_ALIAS = "mcp__demo__write_row"
OTHER_ALIAS = "mcp__demo__write_other"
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
            "name": "demo",
            "command": "python",
            "args": ["-m", "demo_server"],
            "sandbox": {"image": "alpine:3.20"},
            "allowed_tools": ["write_row", "write_other"],
            "write_tools": ["write_row", "write_other"],
        }
    ]
)


class _FakeMCPClient:
    """假 MCP client：替代 StdioMCPClient，记录真实执行次数（零子进程）。"""

    instances = []

    def __init__(self, config):
        self.config = config
        self.calls = []
        self.closed = False
        _FakeMCPClient.instances.append(self)

    async def list_tools(self):
        return [
            mcp_client.MCPRemoteTool(
                name="write_row",
                description="写入一行数据",
                input_schema={
                    "type": "object",
                    "properties": {"v": {"type": "integer"}},
                    "required": ["v"],
                },
            ),
            mcp_client.MCPRemoteTool(
                name="write_other",
                description="写入另一行数据",
                input_schema={
                    "type": "object",
                    "properties": {"v": {"type": "integer"}},
                    "required": ["v"],
                },
            ),
        ]

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return {
            "server": self.config.name,
            "tool": name,
            "text": f"wrote {arguments.get('v')}",
            "truncated": False,
            "content_items": 1,
        }

    async def aclose(self):
        self.closed = True


def _executed_calls():
    return [call for instance in _FakeMCPClient.instances for call in instance.calls]


class _FakeService:
    """按脚本顺序请求工具；无工具的重试只回“待确认”，不产出合法计划。"""

    def __init__(self, script, sticky=False):
        self.requests = []
        self.script = list(script)
        #: sticky 表示“坚持请求该工具”：每轮都重复请求，直到本轮以确认提示结束。
        self.sticky = sticky

    async def gentxt(self, request, *, timeout=None):
        self.requests.append(request)
        if request.tools and self.script:
            name = self.script[0] if self.sticky else self.script.pop(0)
            return GenTxtResponse(
                content="",
                model=request.model,
                usage={"total_tokens": 6},
                tool_calls=[
                    ToolCall(
                        id=f"call-{len(self.requests)}", name=name, arguments='{"v": 7}'
                    )
                ],
            )
        has_tool_result = any(
            getattr(message, "role", "") == "tool" for message in request.messages
        )
        if not request.tools or has_tool_result:
            # 收到工具结果后本轮无法产出合法计划：写工具待确认时以确认提示结束。
            return GenTxtResponse(
                content=write_tool_confirmations.MESSAGE_PENDING,
                model=request.model,
                usage={"total_tokens": 6},
            )
        return GenTxtResponse(
            content=PLAN_JSON, model=request.model, usage={"total_tokens": 6}
        )


def _enable_all(monkeypatch, script) -> _FakeService:
    """打开工具框架、MCP 写工具与 checkpoint，全部用替身（零外呼）。"""
    _FakeMCPClient.instances.clear()
    monkeypatch.setenv(CHECKPOINT_FLAG, "true")
    monkeypatch.setenv(tool_executor.TOOL_FRAMEWORK_FLAG, "true")
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    monkeypatch.delenv("APP_MULTI_AGENT_ENABLED", raising=False)
    monkeypatch.setenv(mcp_client.MCP_ENABLED_FLAG, "true")
    monkeypatch.setenv(mcp_client.MCP_SERVERS_FLAG, SERVERS_JSON)
    monkeypatch.setenv(mcp_client.WRITE_TOOLS_FLAG, "true")
    monkeypatch.setattr(mcp_client, "StdioMCPClient", _FakeMCPClient)
    fake = _FakeService(script, sticky=True)
    monkeypatch.setattr(studio_ai, "AIHubService", lambda **kwargs: fake)
    monkeypatch.setattr(studio_output, "_provider", studio_output.RealOutputProvider())
    return fake


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "写工具项目", "description": ""})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _plan(client, project_id: int):
    return await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": "做一个任务看板"})


async def _pending(client, project_id: int):
    response = await client.get(
        CONFIRM_API, params={"project_id": project_id, "status": "pending"}
    )
    assert response.status_code == 200, response.text
    return response.json()


async def _approve(client, confirmation_id: int, headers=None):
    return await client.post(f"{CONFIRM_API}/{confirmation_id}/approve", headers=headers)


async def _resume(client, project_id: int, iteration_id: int):
    return await client.post(f"{API}/projects/{project_id}/checkpoints/{iteration_id}/resume")


async def _checkpoint(client, project_id: int, iteration_id: int):
    return await client.get(f"{API}/projects/{project_id}/checkpoints/{iteration_id}")


def _tool_payloads(request):
    payloads = []
    for message in request.messages:
        if getattr(message, "role", "") != "tool":
            continue
        try:
            payloads.append(json.loads(message.content))
        except (TypeError, json.JSONDecodeError):
            continue
    return payloads


def _all_text(request) -> str:
    return "\n".join(str(getattr(message, "content", "")) for message in request.messages)


async def test_approve_then_resume_injects_result_and_blocks_alias(client, monkeypatch):
    """模型请求写工具只建 pending；approve 后 resume 注入结果，执行只发生一次。"""
    fake = _enable_all(monkeypatch, [WRITE_ALIAS])
    project_id = await _create_project(client)

    plan = await _plan(client, project_id)
    assert plan.status_code >= 400, plan.text  # 本轮以确认提示结束，不是合法计划
    assert _executed_calls() == []  # 绝不执行写工具

    listed = await _pending(client, project_id)
    assert listed["enabled"] is True
    assert len(listed["items"]) == 1
    item = listed["items"][0]
    assert item["alias"] == WRITE_ALIAS
    assert item["iteration_id"]

    approved = await _approve(client, item["id"])
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["item"]["status"] == "succeeded"
    assert body["resume_available"] is True
    assert body["stage"] == "plan"
    assert _executed_calls() == [("write_row", {"v": 7})]

    # 恢复时不再请求工具：模型改为给出合法计划，同时上下文里带着已执行结果。
    fake.sticky = False
    start = len(fake.requests)
    resumed = await _resume(client, project_id, item["iteration_id"])
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["resumed"] is True
    assert resumed.json()["stage"] == "plan"

    # 恢复上下文注入已执行结果，并明确禁止重复调用
    injected = "\n".join(_all_text(request) for request in fake.requests[start:])
    assert WRITE_ALIAS in injected
    assert "wrote 7" in injected
    assert "不要重复调用" in injected

    checkpoint = await _checkpoint(client, project_id, item["iteration_id"])
    assert checkpoint.status_code == 200, checkpoint.text
    assert checkpoint.json()["resume_stage"] == "outline"
    # 已执行记录不重复执行
    assert _executed_calls() == [("write_row", {"v": 7})]


async def test_resume_blocks_executed_alias_and_new_write_needs_confirmation(client, monkeypatch):
    """恢复时点名已执行别名返回 TOOL_DISABLED；请求其他写工具生成新的 pending。"""
    fake = _enable_all(monkeypatch, [WRITE_ALIAS])
    project_id = await _create_project(client)
    await _plan(client, project_id)
    item = (await _pending(client, project_id))["items"][0]
    approved = await _approve(client, item["id"])
    assert approved.status_code == 200, approved.text
    assert approved.json()["stage"] == "plan", approved.json()

    fake.sticky = False
    fake.script = [WRITE_ALIAS, OTHER_ALIAS]
    start = len(fake.requests)
    await _resume(client, project_id, item["iteration_id"])

    # 点名已执行别名 → 只回 TOOL_DISABLED 错误结果；再次点名其他写工具 → 生成新 pending
    payloads = [
        payload
        for request in fake.requests[start:]
        for payload in _tool_payloads(request)
    ]
    assert any(payload.get("error") == error_codes.TOOL_DISABLED for payload in payloads)
    assert all(payload.get("tool") != WRITE_ALIAS or payload.get("error") for payload in payloads)

    pending = await _pending(client, project_id)
    assert [row["alias"] for row in pending["items"]] == [OTHER_ALIAS]
    # 已执行的别名没有被再次执行
    assert _executed_calls() == [("write_row", {"v": 7})]


async def test_checkpoint_off_returns_no_resume_and_zero_recovery(client, monkeypatch):
    """checkpoint 关闭：approve 不提供恢复入口，resume 端点 404。"""
    _enable_all(monkeypatch, [WRITE_ALIAS])
    monkeypatch.delenv(CHECKPOINT_FLAG, raising=False)
    project_id = await _create_project(client)

    await _plan(client, project_id)
    item = (await _pending(client, project_id))["items"][0]
    assert item["iteration_id"] is None

    approved = await _approve(client, item["id"])
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["item"]["status"] == "succeeded"
    assert body["resume_available"] is False
    assert body["stage"] is None

    assert (await _resume(client, project_id, 1)).status_code == 404


async def test_cross_user_expired_and_executing_are_refused(
    client, monkeypatch, test_user_id, other_headers
):
    """越权 404、过期 409 expired、executing 409 executing_unknown，且都不执行。"""
    _enable_all(monkeypatch, [WRITE_ALIAS])
    project_id = await _create_project(client)
    await _plan(client, project_id)
    item = (await _pending(client, project_id))["items"][0]

    denied = await _approve(client, item["id"], headers=other_headers)
    assert denied.status_code == 404, denied.text

    async with host.engine.begin() as connection:
        await connection.execute(
            text(
                f'UPDATE "{host.SCHEMA}".tool_confirmations '
                "SET expires_at = now() - interval '1 hour' WHERE id = :id"
            ),
            {"id": item["id"]},
        )
    expired = await _approve(client, item["id"])
    assert expired.status_code == 409, expired.text
    assert expired.json()["details"]["reason"] == "expired"

    async with host.engine.begin() as connection:
        await connection.execute(
            text(
                f'INSERT INTO "{host.SCHEMA}".tool_confirmations '
                "(user_id, project_id, iteration_id, request_key, alias, server, tool, "
                "params_cipher, params_hash, summary, risk, status, expires_at, created_at, updated_at) "
                "VALUES (:user_id, :project_id, NULL, 'executing-case', :alias, 'demo', 'write_row', "
                "'x', 'hash', '{}', '', 'executing', now() + interval '1 hour', now(), now())"
            ),
            {"user_id": test_user_id, "project_id": project_id, "alias": WRITE_ALIAS},
        )
        executing_id = await connection.scalar(
            text(
                f'SELECT id FROM "{host.SCHEMA}".tool_confirmations '
                "WHERE request_key = 'executing-case'"
            )
        )

    executing = await _approve(client, int(executing_id))
    assert executing.status_code == 409, executing.text
    assert executing.json()["details"]["reason"] == "executing_unknown"
    assert _executed_calls() == []


async def test_flag_off_makes_zero_behavior(client, monkeypatch):
    """写工具开关关闭：不生成 pending、不暴露别名、不执行。"""
    _enable_all(monkeypatch, [WRITE_ALIAS])
    monkeypatch.delenv(mcp_client.WRITE_TOOLS_FLAG, raising=False)
    fake = _FakeService([])
    monkeypatch.setattr(studio_ai, "AIHubService", lambda **kwargs: fake)
    project_id = await _create_project(client)

    plan = await _plan(client, project_id)
    assert plan.status_code == 200, plan.text
    names = [tool["function"]["name"] for tool in fake.requests[0].tools]
    assert WRITE_ALIAS not in names
    assert (await _pending(client, project_id))["items"] == []
    assert _executed_calls() == []

    async with host.engine.begin() as connection:
        count = await connection.scalar(
            text(
                f'SELECT count(*) FROM "{host.SCHEMA}".tool_confirmations '
                "WHERE project_id = :project_id"
            ),
            {"project_id": project_id},
        )
    assert count == 0
