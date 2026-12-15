"""Phase 6 第八块：写工具门禁与确认记录单测（SQLite 内存库 + 假 MCP client）。

覆盖：开关关闭不暴露写工具、写工具请求只建 pending 不执行、幂等、
approve 只执行一次、reject 不执行、跨用户 404、过期、重复审批、
参数改动的哈希校验、执行失败、摘要脱敏。
零真实网络、零真实 AI、零真实写操作。
"""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from core import error_codes
from core.exceptions import AppError, NotFoundError
from models.tool_confirmation import ToolConfirmation
from services import agent_tool_calling, mcp_client, write_tool_confirmations

FLAG = mcp_client.WRITE_TOOLS_FLAG
MCP_FLAG = mcp_client.MCP_ENABLED_FLAG
SERVERS = mcp_client.MCP_SERVERS_FLAG
SECRET = "test-secret-for-confirmations"


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("APP_AUTH_SECRET", SECRET)
    monkeypatch.setenv("APP_TOOL_FRAMEWORK_ENABLED", "1")
    monkeypatch.delenv(FLAG, raising=False)
    monkeypatch.delenv(MCP_FLAG, raising=False)


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(ToolConfirmation.__table__.create)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


def _tool(name="write_row", server="demo", operation=mcp_client.tool_registry.TOOL_OPERATION_WRITE):
    return mcp_client.MCPTool(
        server=server,
        name=name,
        description="d",
        parameters={"type": "object", "properties": {}, "required": []},
        operation=operation,
        alias=mcp_client.provider_alias(server, name),
    )


def _servers_config(write=True):
    item = {
        "name": "demo",
        "transport": "stdio",
        "command": "python",
        "allowed_tools": ["write_row"],
        "sandbox": {"image": "alpine:3.20"},
    }
    if write:
        item["write_tools"] = ["write_row"]
    return json.dumps([item])


async def test_flag_off_hides_write_tools_and_blocks_confirmation(db, monkeypatch):
    monkeypatch.setenv(MCP_FLAG, "1")
    monkeypatch.setenv(SERVERS, _servers_config())
    runner = agent_tool_calling.ToolLoopRunner(user_id="u1", project_id=7, settings_loader=_none, mcp_loader=_catalog)
    await runner._prepare()

    assert "mcp__demo__write_row" not in [item["function"]["name"] for item in runner.tools]
    with pytest.raises(NotFoundError):
        await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 1})


async def _none(_user_id: str):
    return frozenset()


async def _catalog():
    configs = mcp_client.server_configs()
    tools = [_tool()] if configs and configs[0].write_tools else []
    return mcp_client.build_catalog(tools, configs)


async def test_flag_on_exposes_write_tool_and_only_creates_pending(db, monkeypatch):
    monkeypatch.setenv(MCP_FLAG, "1")
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv(SERVERS, _servers_config())
    calls = []

    async def complete(_messages, tools):
        if tools:
            return agent_tool_calling.ToolTurn(
                content="",
                tool_calls=(agent_tool_calling.ToolCall(id="c1", name="mcp__demo__write_row", arguments='{"v": 1}'),),
            )
        return agent_tool_calling.ToolTurn(content="done")

    runner = agent_tool_calling.ToolLoopRunner(
        db,
        user_id="u1",
        project_id=7,
        settings_loader=_none,
        mcp_loader=_catalog,
        mcp_factory=lambda _cfg: calls.append("client") or _UnexpectedClient(),
    )
    await runner._prepare()
    assert "mcp__demo__write_row" in [item["function"]["name"] for item in runner.tools]

    content = await runner.run([], complete)

    assert content == write_tool_confirmations.MESSAGE_PENDING
    assert calls == []  # 绝不创建连接、绝不执行
    rows = (await db.execute(select(ToolConfirmation))).scalars().all()
    assert len(rows) == 1
    assert rows[0].status == write_tool_confirmations.STATUS_PENDING
    assert json.loads(rows[0].summary) == {"v": 1}
    assert "pending_confirmation" == runner.summary()["stop_reason"]


class _UnexpectedClient:
    async def list_tools(self):  # pragma: no cover - 不应被调用
        raise AssertionError("写工具请求不应创建 MCP 连接")

    async def call_tool(self, name, arguments):  # pragma: no cover
        raise AssertionError(f"写工具不应被执行：{name}")

    async def aclose(self):
        return None


async def test_pending_is_idempotent(db, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    first = await write_tool_confirmations.create_pending(
        db,
        user_id="u1",
        tool=_tool(),
        arguments={"v": 1},
        run_id="r1",
        iteration_id=3,
    )
    second = await write_tool_confirmations.create_pending(
        db,
        user_id="u1",
        tool=_tool(),
        arguments={"v": 1},
        run_id="r1",
        iteration_id=3,
    )
    assert first["id"] == second["id"]
    rows = (await db.execute(select(ToolConfirmation))).scalars().all()
    assert len(rows) == 1


async def test_summary_masks_secrets_and_truncates(db, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    payload = await write_tool_confirmations.create_pending(
        db,
        user_id="u1",
        tool=_tool(),
        arguments={"api_token": "super-secret-value", "note": "x" * 200},
    )
    assert payload["arguments"]["api_token"] == "***"
    assert payload["arguments"]["note"].endswith("…")
    assert payload["risk"] == write_tool_confirmations.RISK_HINT


class _FakeClient:
    def __init__(self, output=None, error=None):
        self.output = output or {"text": "ok"}
        self.error = error
        self.calls = 0
        self.closed = False

    async def list_tools(self):  # pragma: no cover
        return []

    async def call_tool(self, name, arguments):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.output

    async def aclose(self):
        self.closed = True


def _patch_servers(monkeypatch):
    monkeypatch.setenv(MCP_FLAG, "1")
    monkeypatch.setenv(FLAG, "1")
    monkeypatch.setenv(SERVERS, _servers_config())


async def test_approve_executes_once_and_is_single_use(db, monkeypatch):
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 1})
    client = _FakeClient()

    item = await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)

    assert item["status"] == write_tool_confirmations.STATUS_APPROVED
    assert client.calls == 1 and client.closed is True
    with pytest.raises(AppError) as excinfo:
        await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)
    assert excinfo.value.code == error_codes.TOOL_CONFIRMATION_REQUIRED
    assert client.calls == 1


async def test_reject_never_executes(db, monkeypatch):
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 2})
    client = _FakeClient()

    item = await write_tool_confirmations.reject(db, "u1", created["id"])

    assert item["status"] == write_tool_confirmations.STATUS_REJECTED
    assert client.calls == 0
    with pytest.raises(AppError):
        await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)
    assert client.calls == 0


async def test_cross_user_and_missing_are_404(db, monkeypatch):
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 3})
    with pytest.raises(NotFoundError):
        await write_tool_confirmations.approve(db, "u2", created["id"])
    with pytest.raises(NotFoundError):
        await write_tool_confirmations.reject(db, "u2", created["id"])
    with pytest.raises(NotFoundError):
        await write_tool_confirmations.approve(db, "u1", created["id"] + 999)


async def test_expired_confirmation_is_rejected(db, monkeypatch):
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 4})
    row = (await db.execute(select(ToolConfirmation).where(ToolConfirmation.id == created["id"]))).scalars().one()
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db.commit()

    with pytest.raises(AppError) as excinfo:
        await write_tool_confirmations.approve(db, "u1", created["id"])
    assert excinfo.value.details.get("reason") == "expired"
    await db.refresh(row)
    assert row.status == write_tool_confirmations.STATUS_EXPIRED


async def test_tampered_params_are_rejected(db, monkeypatch):
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 5})
    row = (await db.execute(select(ToolConfirmation).where(ToolConfirmation.id == created["id"]))).scalars().one()
    row.params_hash = "0" * 64
    await db.commit()

    with pytest.raises(AppError) as excinfo:
        await write_tool_confirmations.approve(db, "u1", created["id"])
    assert excinfo.value.details.get("reason") == "params_changed"


async def test_execution_failure_is_recorded_without_details(db, monkeypatch):
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 6})
    client = _FakeClient(error=mcp_client.MCPCallError(error_codes.TOOL_EXECUTION_FAILED))

    item = await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)

    assert item["status"] == write_tool_confirmations.STATUS_FAILED
    assert item["error_code"] == error_codes.TOOL_EXECUTION_FAILED
    assert "Traceback" not in json.dumps(item)


async def _load_row(db, confirmation_id: int) -> ToolConfirmation:
    rows = await db.execute(select(ToolConfirmation).where(ToolConfirmation.id == confirmation_id))
    return rows.scalars().one()


async def test_claim_is_atomic_so_only_one_winner(db, monkeypatch):
    """并发 approve 的胜负由条件更新决定：第二次占用命中 0 行必须 409。"""
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 7})
    row = await _load_row(db, created["id"])

    await write_tool_confirmations._claim(db, "u1", row)
    with pytest.raises(AppError) as excinfo:
        await write_tool_confirmations._claim(db, "u1", row)

    assert excinfo.value.details.get("reason") == "executing_unknown"
    await db.refresh(row)
    assert row.status == write_tool_confirmations.STATUS_EXECUTING


async def test_executing_retry_is_refused_without_execution(db, monkeypatch):
    """停在 executing 的记录（可能已执行成功）必须人工核对，绝不重试执行。"""
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 8})
    row = await _load_row(db, created["id"])
    row.status = write_tool_confirmations.STATUS_EXECUTING
    await db.commit()
    client = _FakeClient()

    with pytest.raises(AppError) as excinfo:
        await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)

    assert excinfo.value.message == write_tool_confirmations.MESSAGE_EXECUTING_UNKNOWN
    assert excinfo.value.details.get("reason") == "executing_unknown"
    assert client.calls == 0


async def test_commit_failure_after_execution_keeps_executing(db, monkeypatch):
    """MCP 成功后最终状态写失败：记录保持 executing，重试被拒绝且不再执行。"""
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(db, user_id="u1", tool=_tool(), arguments={"v": 9})
    client = _FakeClient()
    original = db.commit
    state = {"n": 0}

    async def flaky_commit():
        state["n"] += 1
        if state["n"] == 2:  # 第 1 次是 _claim 的提交，第 2 次是最终状态提交
            raise RuntimeError("commit boom")
        return await original()

    monkeypatch.setattr(db, "commit", flaky_commit)
    with pytest.raises(AppError) as excinfo:
        await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)
    assert excinfo.value.details.get("reason") == "state_commit_failed"
    assert client.calls == 1
    monkeypatch.setattr(db, "commit", original)
    db.expunge_all()

    status = (
        await db.execute(select(ToolConfirmation.status).where(ToolConfirmation.id == created["id"]))
    ).scalar_one()
    assert status == write_tool_confirmations.STATUS_EXECUTING

    with pytest.raises(AppError) as retry:
        await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)
    assert retry.value.details.get("reason") == "executing_unknown"
    assert client.calls == 1


async def test_list_payload_filters_by_project_iteration_and_status(db, monkeypatch):
    """列表过滤是可选条件：不传保持原语义，传入后只能看到自己的匹配记录。"""
    monkeypatch.setenv(FLAG, "1")
    first = await write_tool_confirmations.create_pending(
        db, user_id="u1", tool=_tool(), arguments={"v": 1},
        project_id=7, iteration_id=31, run_id="r1",
    )
    second = await write_tool_confirmations.create_pending(
        db, user_id="u1", tool=_tool(), arguments={"v": 2},
        project_id=8, iteration_id=32, run_id="r2",
    )
    await write_tool_confirmations.create_pending(
        db, user_id="u2", tool=_tool(), arguments={"v": 3},
        project_id=7, iteration_id=31, run_id="r3",
    )

    default = await write_tool_confirmations.list_payload(db, "u1")
    assert {item["id"] for item in default["items"]} == {first["id"], second["id"]}

    by_project = await write_tool_confirmations.list_payload(db, "u1", project_id=7)
    assert [item["id"] for item in by_project["items"]] == [first["id"]]

    by_iteration = await write_tool_confirmations.list_payload(db, "u1", iteration_id=32)
    assert [item["id"] for item in by_iteration["items"]] == [second["id"]]

    pending_only = await write_tool_confirmations.list_payload(
        db, "u1", status=write_tool_confirmations.STATUS_PENDING
    )
    assert {item["id"] for item in pending_only["items"]} == {first["id"], second["id"]}

    rejected_only = await write_tool_confirmations.list_payload(
        db, "u1", status=write_tool_confirmations.STATUS_REJECTED
    )
    assert rejected_only["items"] == []

    monkeypatch.delenv(FLAG, raising=False)
    disabled = await write_tool_confirmations.list_payload(db, "u1", project_id=7)
    assert disabled == {"enabled": False, "items": []}


async def test_resume_context_injects_executed_result_and_blocks_alias(db, monkeypatch):
    """approve 之后：结果摘要注入恢复上下文，该别名进入阻断集合；作用域限定用户与迭代。"""
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(
        db, user_id="u1", tool=_tool(), arguments={"v": 1},
        project_id=7, iteration_id=31, run_id="r1",
    )
    client = _FakeClient(output={"text": "row written 42"})
    await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)

    context = await write_tool_confirmations.resume_context(
        db, "u1", project_id=7, iteration_id=31
    )
    assert "mcp__demo__write_row" in context["text"]
    assert "row written 42" in context["text"]
    assert "不要重复调用" in context["text"]
    assert context["blocked_aliases"] == frozenset({"mcp__demo__write_row"})
    assert len(context["text"]) <= write_tool_confirmations.RESUME_MAX_CHARS + 20

    empty = {"text": "", "blocked_aliases": frozenset()}
    assert await write_tool_confirmations.resume_context(db, "u1", project_id=7, iteration_id=99) == empty
    assert await write_tool_confirmations.resume_context(db, "u2", project_id=7, iteration_id=31) == empty
    assert await write_tool_confirmations.resume_context(db, "u1", project_id=None, iteration_id=31) == empty


async def test_resume_context_notes_failure_without_blocking(db, monkeypatch):
    """执行失败没有写入外部系统：只提示失败，不阻断该别名（可重新请求并再次确认）。"""
    _patch_servers(monkeypatch)
    created = await write_tool_confirmations.create_pending(
        db, user_id="u1", tool=_tool(), arguments={"v": 5},
        project_id=7, iteration_id=31, run_id="r2",
    )
    client = _FakeClient(error=RuntimeError("boom"))
    await write_tool_confirmations.approve(db, "u1", created["id"], factory=lambda _cfg: client)

    context = await write_tool_confirmations.resume_context(db, "u1", project_id=7, iteration_id=31)
    assert "执行失败" in context["text"]
    assert error_codes.TOOL_EXECUTION_FAILED in context["text"]
    assert context["blocked_aliases"] == frozenset()


async def test_resume_runner_blocks_executed_alias_and_new_write_needs_confirmation(db, monkeypatch):
    """恢复生成：已执行别名不暴露、点名返回 TOOL_DISABLED；其他写工具照常生成新 pending。"""
    _patch_servers(monkeypatch)
    connections = []

    async def two_tools():
        return mcp_client.build_catalog(
            [_tool(), _tool(name="write_other")], mcp_client.server_configs()
        )

    turns = [
        agent_tool_calling.ToolTurn(
            content="",
            tool_calls=(
                agent_tool_calling.ToolCall(id="c1", name="mcp__demo__write_row", arguments='{"v": 1}'),
            ),
        ),
        agent_tool_calling.ToolTurn(
            content="",
            tool_calls=(
                agent_tool_calling.ToolCall(id="c2", name="mcp__demo__write_other", arguments='{"v": 2}'),
            ),
        ),
    ]

    async def complete(_messages, tools):
        if tools:
            return turns.pop(0)
        return agent_tool_calling.ToolTurn(content="done")

    runner = agent_tool_calling.ToolLoopRunner(
        db,
        user_id="u1",
        project_id=7,
        settings_loader=_none,
        mcp_loader=two_tools,
        mcp_factory=lambda _cfg: connections.append("client") or _UnexpectedClient(),
        blocked_aliases=frozenset({"mcp__demo__write_row"}),
    )
    await runner._prepare()
    exposed = [item["function"]["name"] for item in runner.tools]
    assert "mcp__demo__write_row" not in exposed
    assert "mcp__demo__write_other" in exposed

    content = await runner.run([], complete)

    assert content == write_tool_confirmations.MESSAGE_PENDING
    assert connections == []  # 被阻断别名与 pending 写工具都不会执行
    rows = (await db.execute(select(ToolConfirmation))).scalars().all()
    assert [row.alias for row in rows] == ["mcp__demo__write_other"]
    assert rows[0].status == write_tool_confirmations.STATUS_PENDING
    assert error_codes.TOOL_DISABLED in runner.summary()["errors"]
