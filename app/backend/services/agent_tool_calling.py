"""Phase 6：Agent 只读工具 function-calling 最小闭环。

本模块把已启用的只读内置工具与 MCP 白名单工具暴露为 provider 可识别的 function
schema，并在 ``APP_TOOL_FRAMEWORK_ENABLED`` 打开时接管模型调用：模型请求工具 →
校验 → 内置工具经 ``tool_executor`` 执行、MCP 工具经 ``mcp_client`` 执行 →
结果脱敏并按预算裁剪 → 回注上下文 → 有限轮循环。

安全与开关约定：
- 开关关闭（默认）：不构造 runner、不向模型发送 ``tools``、提示词与旧版逐字一致。
- 只读：写类工具、非内置且非 MCP 的来源、禁用工具一律不暴露；即便模型点名也只返回错误结果。
- MCP：只在 ``APP_MCP_ENABLED`` 与 ``allowed_tools`` 白名单同时满足时暴露，
  模型只能通过 provider 安全别名（``mcp__<server>__<tool>``）调用。
- 数据归属：项目级工具必须带 ``project_id``，工具实现内部按 ``user_id + project_id`` 查询。
- 不泄露：错误只回传错误码与固定文案，结果复用 ``sanitize_details`` 脱敏并裁剪。
- 上限：``APP_AGENT_TOOL_MAX_ROUNDS`` 限制工具轮数，``APP_AGENT_TOOL_TOKEN_BUDGET``
  限制累计 token；超限返回明确业务错误，不无限循环。
"""

import contextvars
import json
import logging
import os
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, FrozenSet, List, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.exceptions import AppError, sanitize_details
from schemas.aihub import ChatMessage, ToolCall
from services import (
    mcp_client,
    tool_executor,
    tool_registry,
    user_tool_settings,
    write_tool_confirmations,
)
from services.project_context import estimate_tokens

logger = logging.getLogger(__name__)

MAX_ROUNDS_FLAG = "APP_AGENT_TOOL_MAX_ROUNDS"
TOKEN_BUDGET_FLAG = "APP_AGENT_TOOL_TOKEN_BUDGET"
RESULT_BUDGET_FLAG = "APP_AGENT_TOOL_RESULT_TOKENS"
DEFAULT_MAX_ROUNDS = 2
DEFAULT_TOKEN_BUDGET = 3000
DEFAULT_RESULT_TOKENS = 320

#: 结果裁剪前的最大字符数，避免单条工具结果把上下文撑爆。
MAX_RESULT_CHARS = 4000


@dataclass(frozen=True)
class ToolTurn:
    """一次模型往返：正文与（可选的）工具调用请求。"""

    content: str = ""
    tool_calls: Tuple[ToolCall, ...] = ()
    total_tokens: int = 0


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def max_rounds() -> int:
    return _env_int(MAX_ROUNDS_FLAG, DEFAULT_MAX_ROUNDS)


def token_budget() -> int:
    return _env_int(TOKEN_BUDGET_FLAG, DEFAULT_TOKEN_BUDGET)


def result_token_budget() -> int:
    return _env_int(RESULT_BUDGET_FLAG, DEFAULT_RESULT_TOKENS)


def _strip_titles(value: Any) -> Any:
    """去掉 JSON Schema 里的 title 等展示字段，避免把内部模型类名暴露给模型。"""
    if isinstance(value, dict):
        return {key: _strip_titles(item) for key, item in value.items() if key not in ("title", "description")}
    if isinstance(value, list):
        return [_strip_titles(item) for item in value]
    return value


def _parameters(spec: tool_registry.ToolSpec) -> Dict[str, Any]:
    schema = _strip_titles(spec.input_model.model_json_schema())
    return {
        "type": "object",
        "properties": schema.get("properties") or {},
        "required": list(schema.get("required") or []),
        "additionalProperties": False,
    }


def exposed_tools(extra_disabled: FrozenSet[str] = frozenset()) -> List[tool_registry.ToolSpec]:
    """当前请求可暴露给模型的工具：开关打开、只读、内置、未禁用且权限满足。

    禁用判断取部署级、请求级与 ``extra_disabled``（用户级）的并集：
    用户关闭的工具既不暴露也不执行。
    """
    if not tool_executor.is_tool_framework_enabled():
        return []
    permissions = tool_executor.permissions_for_user(None)
    specs: List[tool_registry.ToolSpec] = []
    for spec in tool_executor.list_available_tools():
        if spec.name in extra_disabled:
            continue
        if spec.operation != tool_registry.TOOL_OPERATION_READ:
            continue
        if spec.source != tool_registry.TOOL_SOURCE_BUILTIN:
            continue
        if not tool_executor.is_tool_available(spec):
            continue
        if spec.permission not in permissions:
            continue
        specs.append(spec)
    return specs


def tool_definitions(
    extra_disabled: FrozenSet[str] = frozenset(),
    mcp: Optional["mcp_client.MCPToolCatalog"] = None,
    *,
    allow_mcp_write: bool = False,
) -> List[Dict[str, Any]]:
    """provider 可识别的 function-calling schema 列表（内置只读 + MCP 白名单）。

    写工具默认不进入 schema：只有 ``APP_WRITE_TOOLS_ENABLED`` 打开时才暴露
    MCP 写工具，且暴露后也只走确认流程，不会被直接执行。
    """
    definitions = [
        {
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.description,
                "parameters": _parameters(spec),
            },
        }
        for spec in exposed_tools(extra_disabled)
    ]
    if mcp is not None:
        definitions.extend(mcp.definitions(include_write=allow_mcp_write))
    return definitions


def _clip(value: Any, budget_tokens: int) -> Any:
    """按 token 预算裁剪工具结果；超预算时只保留截断预览。"""
    cleaned = sanitize_details(value)
    try:
        text = json.dumps(cleaned, ensure_ascii=False)
    except (TypeError, ValueError):
        return {"truncated": True, "preview": str(cleaned)[:200]}
    if len(text) > MAX_RESULT_CHARS or estimate_tokens(text) > budget_tokens:
        budget_chars = max(80, budget_tokens * 2)
        return {"truncated": True, "preview": text[:budget_chars]}
    return cleaned


def _error_result(name: str, code: str, message: str) -> Dict[str, Any]:
    """统一错误结果：只回错误码与固定文案，不透出异常与内部实现。"""
    return {"ok": False, "tool": name, "error": code, "message": message}


@dataclass(frozen=True)
class _CallRecord:
    tool: str
    ok: bool
    error: Optional[str] = None


_RUNNER: contextvars.ContextVar[Optional["ToolLoopRunner"]] = contextvars.ContextVar("agent_tool_runner", default=None)


def bind_runner(runner: Optional["ToolLoopRunner"]):
    return _RUNNER.set(runner)


def reset_runner(token) -> None:
    _RUNNER.reset(token)


def current_runner() -> Optional["ToolLoopRunner"]:
    return _RUNNER.get()


class ToolLoopRunner:
    """绑定一次生成请求的只读工具循环。

    生产路径必须提供 ``db``（或用 ``settings_loader`` 注入等价读取器）：
    用户级工具开关只在请求内加载一次，缺失时直接报错而不是静默放行全部工具。
    """

    def __init__(
        self,
        db: Optional[AsyncSession] = None,
        *,
        user_id: str,
        project_id: Optional[int],
        run_id: Optional[str] = None,
        rounds: Optional[int] = None,
        tokens: Optional[int] = None,
        result_tokens: Optional[int] = None,
        disabled: Optional[FrozenSet[str]] = None,
        settings_loader: Optional[Callable[[str], Awaitable[FrozenSet[str]]]] = None,
        iteration_id: Optional[int] = None,
        confirmations: Optional[Callable[[Any, Dict[str, Any]], Awaitable[Dict[str, Any]]]] = None,
        mcp_loader: Optional[Callable[[], Awaitable[mcp_client.MCPToolCatalog]]] = None,
        mcp_factory: Optional[Callable[[mcp_client.MCPServerConfig], Any]] = None,
        blocked_aliases: Optional[FrozenSet[str]] = None,
    ):
        self.db = db
        self.user_id = user_id
        self.project_id = project_id
        self.run_id = run_id
        self.max_rounds = rounds or max_rounds()
        self.token_budget = tokens or token_budget()
        self.result_tokens = result_tokens or result_token_budget()
        #: 用户级禁用工具：显式传入视为已解析，否则在 ``_prepare`` 里加载。
        self._disabled: FrozenSet[str] = frozenset(disabled or ())
        self._prepared = disabled is not None
        self._settings_loader = settings_loader
        #: 写工具确认：默认写库，测试可注入替身；写工具永不直接执行。
        self._iteration_id = iteration_id
        self._confirmations = confirmations
        self._pending: List[Dict[str, Any]] = []
        #: MCP 工具目录：默认在首次执行时按部署级配置加载，测试可注入 loader/factory。
        self._mcp_loader = mcp_loader or mcp_client.load_catalog
        self._mcp_factory = mcp_factory
        self._mcp: mcp_client.MCPToolCatalog = mcp_client.MCPToolCatalog()
        self._mcp_blocked: FrozenSet[str] = frozenset()
        #: 恢复生成时已执行过的写工具别名：不暴露、不可执行，模型点名返回 TOOL_DISABLED。
        self._resume_blocked: FrozenSet[str] = frozenset(blocked_aliases or ())
        self._mcp_loaded = False
        self._tools = tool_definitions(self._disabled)
        self._allowed = {spec.name for spec in exposed_tools(self._disabled)}
        self._calls: List[_CallRecord] = []
        self._rounds = 0
        self._stop_reason: Optional[str] = None

    async def _prepare(self) -> None:
        """首次执行前加载用户级开关与 MCP 目录；缺少会话与读取器时报错，绝不静默放行。"""
        if not self._prepared:
            if self._settings_loader is not None:
                disabled = await self._settings_loader(self.user_id)
            elif self.db is not None:
                disabled = await user_tool_settings.load_disabled(self.db, self.user_id)
            else:
                raise RuntimeError("ToolLoopRunner 需要 db 或 settings_loader 才能加载用户级工具开关")
            self._prepared = True
            self._disabled = frozenset(disabled)
            self._refresh_tools()
        if not self._mcp_loaded:
            await self._load_mcp()

    async def _load_mcp(self) -> None:
        """加载 MCP 目录；失败只记日志并降级为空目录，不阻断生成。"""
        self._mcp_loaded = True
        if not tool_executor.is_tool_framework_enabled():
            return
        try:
            catalog = await self._mcp_loader()
        except Exception:  # noqa: BLE001 - MCP 目录不可用不得中断生成
            logger.warning("MCP 工具目录加载失败，本次不暴露 MCP 工具", exc_info=True)
            return
        blocked = self._disabled | tool_executor.disabled_tools() | self._resume_blocked
        self._mcp_blocked = catalog.aliases - catalog.excluding(blocked).aliases
        self._mcp = catalog.excluding(blocked)
        self._refresh_tools()

    def _refresh_tools(self) -> None:
        """按当前内置工具与 MCP 目录重算 schema 与可执行集合（写工具受总开关约束）。"""
        allow_write = mcp_client.is_write_tools_enabled()
        self._tools = tool_definitions(self._disabled, self._mcp, allow_mcp_write=allow_write)
        allowed = {spec.name for spec in exposed_tools(self._disabled)}
        mcp_aliases = {
            tool.alias
            for tool in self._mcp.tools
            if allow_write or tool.operation != tool_registry.TOOL_OPERATION_WRITE
        }
        self._allowed = allowed | mcp_aliases

    async def aclose(self) -> None:
        """关闭本次请求持有的 MCP 连接；幂等，可在未加载 MCP 时调用。"""
        catalog, self._mcp = self._mcp, mcp_client.MCPToolCatalog()
        self._mcp_blocked = frozenset()
        self._mcp_loaded = True
        try:
            await catalog.aclose()
        except Exception:  # noqa: BLE001 - 清理失败不得覆盖业务结果
            logger.warning("关闭 MCP 连接失败", exc_info=True)

    @property
    def active(self) -> bool:
        return bool(self._tools)

    @property
    def tools(self) -> List[Dict[str, Any]]:
        return self._tools

    def summary(self) -> Optional[Dict[str, Any]]:
        """checkpoint / 交接记录只存摘要，不存完整工具结果。"""
        if not self._calls and not self._stop_reason:
            return None
        summary = {
            "rounds": self._rounds,
            "calls": len(self._calls),
            "tools": sorted({record.tool for record in self._calls}),
            "errors": sorted({record.error for record in self._calls if record.error}),
            "stop_reason": self._stop_reason,
        }
        if self._pending:
            summary["pending_confirmations"] = [item.get("id") for item in self._pending]
        return summary

    def _rejection(self, name: str) -> str:
        """模型点名了未暴露工具时给出精确错误码，绝不执行。"""
        if name in self._mcp_blocked:
            # MCP 工具存在但被部署级或用户级禁用：不暴露，也不执行。
            return error_codes.TOOL_DISABLED
        mcp_tool = self._mcp.get(name)
        if mcp_tool is not None:
            if mcp_tool.operation == tool_registry.TOOL_OPERATION_WRITE and not mcp_client.is_write_tools_enabled():
                # 写工具总开关关闭：工具存在但不可用，绝不执行。
                return error_codes.TOOL_CONFIRMATION_REQUIRED
            return error_codes.TOOL_PERMISSION_DENIED
        spec = tool_registry.get_tool(name)
        if spec is None:
            return error_codes.TOOL_NOT_FOUND
        if name in tool_executor.effective_disabled_tools() or name in self._disabled:
            return error_codes.TOOL_DISABLED
        if spec.operation != tool_registry.TOOL_OPERATION_READ:
            return error_codes.TOOL_CONFIRMATION_REQUIRED
        if spec.source != tool_registry.TOOL_SOURCE_BUILTIN:
            return error_codes.TOOL_SOURCE_UNAVAILABLE
        return error_codes.TOOL_PERMISSION_DENIED

    async def _invoke(self, call: ToolCall) -> Dict[str, Any]:
        name = call.name
        if name not in self._allowed:
            # 未暴露的工具（未知、禁用、写类、非内置或权限不足）一律拒绝执行。
            code = self._rejection(name)
            self._calls.append(_CallRecord(name, False, error=code))
            return _error_result(name, code, error_codes.ERROR_MESSAGES[code])

        try:
            arguments = json.loads(call.arguments or "{}")
        except (TypeError, json.JSONDecodeError):
            arguments = None
        if not isinstance(arguments, dict):
            self._calls.append(_CallRecord(name, False, error_codes.TOOL_INPUT_INVALID))
            return _error_result(
                name,
                error_codes.TOOL_INPUT_INVALID,
                error_codes.ERROR_MESSAGES[error_codes.TOOL_INPUT_INVALID],
            )

        mcp_tool = self._mcp.get(name)
        if mcp_tool is not None:
            if mcp_tool.operation == tool_registry.TOOL_OPERATION_WRITE:
                return await self._request_confirmation(mcp_tool, arguments)
            return await self._invoke_mcp(mcp_tool, arguments)

        try:
            result = await tool_executor.execute_tool(
                name,
                context=tool_executor.ToolContext(
                    db=self.db,
                    user_id=self.user_id,
                    project_id=self.project_id,
                    run_id=self.run_id,
                ),
                permissions=tool_executor.permissions_for_user(None),
                raw_input=arguments,
                for_generation=True,
            )
        except AppError as exc:
            self._calls.append(_CallRecord(name, False, error=exc.code))
            return _error_result(name, exc.code, exc.message)
        except Exception:  # noqa: BLE001 - 工具失败不得中断生成
            logger.exception("模型工具调用失败：%s", name)
            code = error_codes.TOOL_EXECUTION_FAILED
            self._calls.append(_CallRecord(name, False, error=code))
            return _error_result(name, code, error_codes.ERROR_MESSAGES[code])

        self._calls.append(_CallRecord(name, True))
        return {
            "ok": True,
            "tool": name,
            "result": _clip(result.output, self.result_tokens),
        }

    async def _invoke_mcp(self, tool: "mcp_client.MCPTool", arguments: Dict[str, Any]) -> Dict[str, Any]:
        """按别名调用 MCP 工具；失败只回固定错误码，让模型自行纠错或换路。"""
        try:
            output = await self._mcp.call(tool.alias, arguments, factory=self._mcp_factory)
        except mcp_client.MCPCallError as exc:
            self._calls.append(_CallRecord(tool.alias, False, error=exc.code))
            return _error_result(tool.alias, exc.code, exc.message)
        except Exception:  # noqa: BLE001 - 外部 server 异常不得中断生成
            logger.exception("MCP 工具调用失败：%s", tool.alias)
            code = error_codes.TOOL_EXECUTION_FAILED
            self._calls.append(_CallRecord(tool.alias, False, error=code))
            return _error_result(tool.alias, code, error_codes.ERROR_MESSAGES[code])

        self._calls.append(_CallRecord(tool.alias, True))
        return {
            "ok": True,
            "tool": tool.alias,
            "result": _clip(output, self.result_tokens),
        }

    async def _request_confirmation(self, tool: "mcp_client.MCPTool", arguments: Dict[str, Any]) -> Dict[str, Any]:
        """写工具绝不执行：只落一条待确认记录并结束本轮。"""
        code = error_codes.TOOL_CONFIRMATION_REQUIRED
        try:
            if self._confirmations is not None:
                payload = await self._confirmations(tool, arguments)
            elif self.db is not None:
                payload = await write_tool_confirmations.create_pending(
                    self.db,
                    user_id=self.user_id,
                    tool=tool,
                    arguments=arguments,
                    project_id=self.project_id,
                    iteration_id=self._iteration_id,
                    run_id=self.run_id,
                )
            else:
                raise RuntimeError("写工具确认需要 db 或 confirmations 注入")
        except Exception:  # noqa: BLE001 - 建记录失败不得中断生成
            logger.exception("创建写工具确认记录失败：%s", tool.alias)
            self._calls.append(_CallRecord(tool.alias, False, error=code))
            return _error_result(tool.alias, code, error_codes.ERROR_MESSAGES[code])

        self._stop_reason = "pending_confirmation"
        self._pending.append(payload)
        self._calls.append(_CallRecord(tool.alias, True))
        return {
            "ok": False,
            "tool": tool.alias,
            "status": "pending_confirmation",
            "confirmation_id": payload.get("id"),
            "message": write_tool_confirmations.MESSAGE_PENDING,
        }

    async def run(
        self,
        messages: Sequence[ChatMessage],
        complete: Callable[[Sequence[ChatMessage], Optional[List[Dict[str, Any]]]], Awaitable[ToolTurn]],
        *,
        stage: str = "",
    ) -> str:
        """执行有限轮工具循环并返回最终正文。

        ``complete`` 为单次模型往返：入参为消息与（或为 None 的）工具定义，
        返回 ``ToolTurn``。轮数用尽后再问一次且不提供工具，强制模型给出结论；
        仍未产出正文则按明确错误返回，避免静默空响应。

        结束时必定关闭 MCP 连接（幂等）：同一 runner 的 ``tools/list`` 与多轮
        ``tools/call`` 复用每个 server 的一个 client，避免每次调用重起子进程。
        """
        try:
            return await self._run_loop(messages, complete, stage=stage)
        finally:
            await self.aclose()

    async def _run_loop(
        self,
        messages: Sequence[ChatMessage],
        complete: Callable[[Sequence[ChatMessage], Optional[List[Dict[str, Any]]]], Awaitable[ToolTurn]],
        *,
        stage: str = "",
    ) -> str:
        await self._prepare()
        working: List[ChatMessage] = list(messages)
        if not self._tools:
            # 用户关闭了全部工具：按无工具链路单次往返，请求参数与旧版一致。
            return (await complete(working, None)).content
        spent = 0
        while True:
            allow_tools = self._rounds < self.max_rounds
            turn = await complete(working, self._tools if allow_tools else None)
            spent += max(0, turn.total_tokens)
            if not turn.tool_calls:
                return turn.content
            if not allow_tools:
                # 已达轮数上限：有正文就按降级返回，否则明确报错。
                self._stop_reason = "max_rounds"
                if turn.content:
                    return turn.content
                raise AppError(error_codes.TOOL_MAX_ROUNDS_EXCEEDED, http_status=429)
            if spent >= self.token_budget:
                self._stop_reason = "token_budget"
                if turn.content:
                    return turn.content
                raise AppError(
                    error_codes.TOOL_BUDGET_EXCEEDED,
                    http_status=429,
                    details={"stage": stage, "spent_tokens": spent},
                )

            working.append(
                ChatMessage(
                    role="assistant",
                    content=turn.content or "",
                    tool_calls=list(turn.tool_calls),
                )
            )
            for call in turn.tool_calls:
                payload = await self._invoke(call)
                if payload.get("status") == "pending_confirmation":
                    # 写工具只登记待确认，本轮立即停止，等待用户确认。
                    self._stop_reason = "pending_confirmation"
                    return turn.content or write_tool_confirmations.MESSAGE_PENDING
                working.append(
                    ChatMessage(
                        role="tool",
                        content=json.dumps(payload, ensure_ascii=False),
                        tool_call_id=call.id or "call-0",
                    )
                )
            self._rounds += 1
