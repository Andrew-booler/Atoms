"""Phase 6：统一的工具执行与权限模型。

约定：
- ``APP_TOOL_FRAMEWORK_ENABLED`` 默认关闭；关闭时工具不可发现、不可执行（统一 404），
  与升级前行为一致，出问题只需回退环境变量。
- ``APP_TOOL_DISABLED_TOOLS`` 用逗号分隔禁用工具名；禁用后不出现在列表、执行返回
  ``TOOL_DISABLED``。选择环境变量而非配置表：无需迁移、部署级回滚即可生效。
- 权限按“已登录用户的只读能力”收敛，真正的数据隔离由调用方先校验项目归属、
  工具实现再按 user_id + project_id 查询，两层都不能省。
- 读类工具可直接执行；写类工具必须显式确认（``confirmed=True``），且生成链路
  （``for_generation=True``）永远拒绝写类工具，避免静默修改数据。
- MCP / 连接器来源本块只做注册与列出预留；未接入适配器时统一返回
  ``TOOL_SOURCE_UNAVAILABLE``，不执行任何真实外部调用。
- 所有失败都转成统一 ``AppError``（TOOL_* 错误码），不透出内部堆栈。
"""
import asyncio
import contextvars
import logging
import os
import time
import weakref
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Optional

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.exceptions import AppError, InternalError, NotFoundError, ValidationError
from services import tool_registry

logger = logging.getLogger(__name__)

TOOL_FRAMEWORK_FLAG = "APP_TOOL_FRAMEWORK_ENABLED"
TOOL_DISABLED_FLAG = "APP_TOOL_DISABLED_TOOLS"
TOOL_CONCURRENCY_FLAG = "APP_TOOL_MAX_CONCURRENCY"
DEFAULT_TOOL_CONCURRENCY = 2

PROJECT_READ = "project:read"
ARTIFACT_READ = "artifact:read"


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def is_tool_framework_enabled() -> bool:
    return _env_enabled(TOOL_FRAMEWORK_FLAG, False)


def disabled_tools() -> FrozenSet[str]:
    """读取部署级禁用名单；空值与未配置都视为全部启用。"""
    raw = os.environ.get(TOOL_DISABLED_FLAG, "")
    return frozenset(name.strip() for name in raw.split(",") if name.strip())


#: 请求内绑定的用户级禁用工具；未绑定为空集，行为与部署级配置完全一致。
_USER_DISABLED: contextvars.ContextVar[FrozenSet[str]] = contextvars.ContextVar(
    "user_disabled_tools", default=frozenset()
)


def set_user_disabled_tools(disabled: FrozenSet[str]):
    """绑定当前请求的用户级禁用集合，返回 token 供 finally 复位。"""
    return _USER_DISABLED.set(frozenset(disabled))


def reset_user_disabled_tools(token) -> None:
    _USER_DISABLED.reset(token)


def user_disabled_tools() -> FrozenSet[str]:
    return _USER_DISABLED.get()


def effective_disabled_tools() -> FrozenSet[str]:
    """部署级与用户级禁用的并集：两者都不能被单侧放开。"""
    return disabled_tools() | user_disabled_tools()


def max_concurrency() -> int:
    """工具并发上限：默认 2，非法或非正数回退默认。"""
    raw = os.environ.get(TOOL_CONCURRENCY_FLAG, "")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_TOOL_CONCURRENCY
    return value if value > 0 else DEFAULT_TOOL_CONCURRENCY


def permissions_for_user(_user: Any) -> FrozenSet[str]:
    """当前阶段已登录用户只获得只读能力；写工具与外部连接器在后续增量再授予。"""
    return frozenset({PROJECT_READ, ARTIFACT_READ})


def is_tool_available(spec: tool_registry.ToolSpec) -> bool:
    """当前部署与当前用户能否真正执行该工具；禁用或来源未接入都视为不可用。"""
    if spec.name in effective_disabled_tools():
        return False
    return spec.source == tool_registry.TOOL_SOURCE_BUILTIN


def list_available_tools() -> list[tool_registry.ToolSpec]:
    """列出未禁用工具；MCP/连接器仅用于展示（available=False），不参与执行。"""
    if not is_tool_framework_enabled():
        return []
    blocked = effective_disabled_tools()
    return [spec for spec in tool_registry.list_tools() if spec.name not in blocked]


@dataclass(frozen=True)
class ToolContext:
    """一次工具调用的上下文；项目类工具必须带 project_id 且已通过归属校验。"""

    db: AsyncSession
    user_id: str
    project_id: Optional[int] = None
    run_id: Optional[str] = None


@dataclass(frozen=True)
class ToolExecution:
    name: str
    output: Dict[str, Any]
    duration_ms: int


#: 每个事件循环、每个并发档位一个信号量；WeakKeyDictionary 保证循环退出后可回收。
_LIMITERS: "weakref.WeakKeyDictionary[Any, Dict[int, asyncio.Semaphore]]" = (
    weakref.WeakKeyDictionary()
)


def _limiter(limit: int) -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    buckets = _LIMITERS.setdefault(loop, {})
    semaphore = buckets.get(limit)
    if semaphore is None:
        semaphore = asyncio.Semaphore(limit)
        buckets[limit] = semaphore
    return semaphore


async def _invoke(spec: tool_registry.ToolSpec, context: ToolContext, payload: Any) -> dict:
    # 信号量等待也计入工具超时预算：工具排队过久按 TOOL_TIMEOUT 处理，
    # 避免工具执行与 AI 并发槽位无限叠加。
    async with _limiter(max_concurrency()):
        return await spec.handler(context, payload)


async def execute_tool(
    name: str,
    *,
    context: ToolContext,
    permissions: FrozenSet[str],
    raw_input: Optional[Dict[str, Any]] = None,
    confirmed: bool = False,
    for_generation: bool = False,
) -> ToolExecution:
    if not is_tool_framework_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    spec = tool_registry.get_tool(name)
    if spec is None:
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    if name in effective_disabled_tools():
        raise NotFoundError(error_codes.TOOL_DISABLED)

    if spec.source != tool_registry.TOOL_SOURCE_BUILTIN:
        raise AppError(
            error_codes.TOOL_SOURCE_UNAVAILABLE,
            http_status=503,
            details={"tool": name, "source": spec.source},
        )

    if spec.permission not in permissions:
        raise AppError(error_codes.TOOL_PERMISSION_DENIED, http_status=403)

    if spec.operation == tool_registry.TOOL_OPERATION_WRITE:
        # 写类工具：生成链路一律拒绝；交互调用必须显式 confirmed。
        if for_generation or not confirmed:
            raise AppError(
                error_codes.TOOL_CONFIRMATION_REQUIRED,
                http_status=409,
                details={
                    "tool": name,
                    "operation": spec.operation,
                    "reason": "generation" if for_generation else "missing_confirmation",
                },
            )

    if spec.project_scoped and context.project_id is None:
        raise AppError(
            error_codes.TOOL_PERMISSION_DENIED,
            http_status=403,
            details={"reason": "missing_project"},
        )

    try:
        payload = spec.input_model.model_validate(raw_input or {})
    except PydanticValidationError as exc:
        raise ValidationError(
            error_codes.TOOL_INPUT_INVALID,
            details={"tool": name, "errors": exc.errors()},
        ) from exc

    started = time.monotonic()
    try:
        output = await asyncio.wait_for(
            _invoke(spec, context, payload), timeout=spec.timeout_seconds
        )
    except asyncio.TimeoutError as exc:
        raise AppError(
            error_codes.TOOL_TIMEOUT,
            http_status=504,
            retryable=True,
            details={"tool": name, "timeout_seconds": spec.timeout_seconds},
        ) from exc
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一转成工具执行失败
        logger.exception("工具执行失败：%s", name)
        raise InternalError(error_codes.TOOL_EXECUTION_FAILED, details={"tool": name}) from exc

    return ToolExecution(
        name=name,
        output=output,
        duration_ms=int((time.monotonic() - started) * 1000),
    )
