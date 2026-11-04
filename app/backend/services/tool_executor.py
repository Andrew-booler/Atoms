"""Phase 6：统一的工具执行与权限模型。

约定：
- ``APP_TOOL_FRAMEWORK_ENABLED`` 默认关闭；关闭时工具不可发现、不可执行（统一 404），
  与升级前行为一致，出问题只需回退环境变量。
- 权限按“已登录用户的只读能力”收敛，真正的数据隔离由调用方先校验项目归属、
  工具实现再按 user_id + project_id 查询，两层都不能省。
- 所有失败都转成统一 ``AppError``（TOOL_* 错误码），不透出内部堆栈。
"""
import asyncio
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, Optional

from pydantic import ValidationError as PydanticValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.exceptions import AppError, InternalError, NotFoundError, ValidationError
from services import tool_registry

logger = logging.getLogger(__name__)

TOOL_FRAMEWORK_FLAG = "APP_TOOL_FRAMEWORK_ENABLED"

PROJECT_READ = "project:read"
ARTIFACT_READ = "artifact:read"


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def is_tool_framework_enabled() -> bool:
    return _env_enabled(TOOL_FRAMEWORK_FLAG, False)


def permissions_for_user(_user: Any) -> FrozenSet[str]:
    """当前阶段已登录用户只获得只读能力；写工具与外部连接器在后续增量再授予。"""
    return frozenset({PROJECT_READ, ARTIFACT_READ})


def list_available_tools() -> list[tool_registry.ToolSpec]:
    if not is_tool_framework_enabled():
        return []
    return tool_registry.list_tools(tool_registry.TOOL_SOURCE_BUILTIN)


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


async def execute_tool(
    name: str,
    *,
    context: ToolContext,
    permissions: FrozenSet[str],
    raw_input: Optional[Dict[str, Any]] = None,
) -> ToolExecution:
    if not is_tool_framework_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    spec = tool_registry.get_tool(name)
    if spec is None or spec.source != tool_registry.TOOL_SOURCE_BUILTIN:
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    if spec.permission not in permissions:
        raise AppError(error_codes.TOOL_PERMISSION_DENIED, http_status=403)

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
            spec.handler(context, payload), timeout=spec.timeout_seconds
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
