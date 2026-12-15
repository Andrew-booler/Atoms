"""Phase 6 第四块：用户级工具开关。

约定：
- 默认继承部署级配置：表内没有记录即为启用，用户级只覆盖显式关闭的工具；
  因此“打开”等价于删除覆盖记录，避免默认值在库里被冗余固化。
- 只允许开关“只读 + 内置”工具：写工具走确认语义，不在本接口开放；
  部署级 ``APP_TOOL_DISABLED_TOOLS`` 禁用的工具也不能由用户单侧打开。
- 请求内通过 ContextVar 绑定禁用集合，供 ``tool_executor``（执行、列表）与
  ``agent_tool_calling``（function-calling 暴露）统一读取，避免各自读取参数漏配。
- ``APP_TOOL_FRAMEWORK_ENABLED`` 关闭时不查库、不绑定，行为与升级前逐字一致。
"""
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, FrozenSet, List

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.exceptions import AppError, NotFoundError
from models.user_tool_setting import UserToolSetting
from services import tool_executor, tool_registry

logger = logging.getLogger(__name__)

MESSAGE_SAVED = "工具开关已保存。"


async def load_overrides(db: AsyncSession, user_id: str) -> Dict[str, bool]:
    """读取该用户的显式覆盖；未出现的工具按默认启用处理。"""
    rows = await db.execute(
        select(UserToolSetting).where(UserToolSetting.user_id == user_id)
    )
    return {row.tool_key: bool(row.enabled) for row in rows.scalars().all()}


async def load_disabled(db: AsyncSession, user_id: str) -> FrozenSet[str]:
    """只需要禁用集合：执行与暴露路径共用，避免多查一遍全量覆盖。"""
    rows = await db.execute(
        select(UserToolSetting.tool_key).where(
            UserToolSetting.user_id == user_id,
            UserToolSetting.enabled.is_(False),
        )
    )
    return frozenset(rows.scalars().all())


@asynccontextmanager
async def scope_for_user(db: AsyncSession, user_id: str) -> AsyncIterator[FrozenSet[str]]:
    """在请求生命周期内绑定用户级禁用集合；开关关闭时零查询。"""
    if not tool_executor.is_tool_framework_enabled():
        yield frozenset()
        return
    disabled = await load_disabled(db, user_id)
    token = tool_executor.set_user_disabled_tools(disabled)
    try:
        yield disabled
    finally:
        tool_executor.reset_user_disabled_tools(token)


def _toggleable_specs() -> List[tool_registry.ToolSpec]:
    """本接口可展示/可开关的工具：内置、只读、且未被部署级禁用。"""
    blocked = tool_executor.disabled_tools()
    return [
        spec
        for spec in tool_registry.list_tools(source=tool_registry.TOOL_SOURCE_BUILTIN)
        if spec.operation == tool_registry.TOOL_OPERATION_READ and spec.name not in blocked
    ]


def _item(spec: tool_registry.ToolSpec, overrides: Dict[str, bool]) -> Dict[str, Any]:
    return {
        "key": spec.name,
        "name": spec.name,
        "description": spec.description,
        "operation": spec.operation,
        "project_scoped": spec.project_scoped,
        "enabled": overrides.get(spec.name, True),
    }


async def list_payload(db: AsyncSession, user_id: str) -> Dict[str, Any]:
    """工具选择器数据；框架关闭时明确返回未启用，前端据此隐藏入口。"""
    if not tool_executor.is_tool_framework_enabled():
        return {"framework_enabled": False, "tools": [], "message": None}
    overrides = await load_overrides(db, user_id)
    return {
        "framework_enabled": True,
        "tools": [_item(spec, overrides) for spec in _toggleable_specs()],
        "message": None,
    }


def _validate_key(key: str) -> tool_registry.ToolSpec:
    """逐个校验工具键；未知、非内置、写类、部署级禁用分别给出明确错误。"""
    spec = tool_registry.get_tool(key)
    if spec is None:
        raise NotFoundError(error_codes.TOOL_NOT_FOUND, details={"tool": key})
    if spec.source != tool_registry.TOOL_SOURCE_BUILTIN:
        raise AppError(
            error_codes.TOOL_SOURCE_UNAVAILABLE,
            http_status=503,
            details={"tool": key, "source": spec.source},
        )
    if spec.operation != tool_registry.TOOL_OPERATION_READ:
        raise AppError(
            error_codes.TOOL_PERMISSION_DENIED,
            http_status=403,
            details={"tool": key, "operation": spec.operation, "reason": "write_tool"},
        )
    if key in tool_executor.disabled_tools():
        raise NotFoundError(error_codes.TOOL_DISABLED, details={"tool": key})
    return spec


async def update_tools(
    db: AsyncSession, user_id: str, items: Dict[str, bool]
) -> Dict[str, Any]:
    """保存开关：关闭写入覆盖记录，打开删除覆盖记录（恢复默认）。"""
    if not tool_executor.is_tool_framework_enabled():
        raise NotFoundError(error_codes.TOOL_NOT_FOUND)

    for key in items:
        _validate_key(key)

    rows = await db.execute(
        select(UserToolSetting).where(
            UserToolSetting.user_id == user_id,
            UserToolSetting.tool_key.in_(list(items)),
        )
    )
    existing = {row.tool_key: row for row in rows.scalars().all()}
    for key, enabled in items.items():
        row = existing.get(key)
        if enabled:
            if row is not None:
                await db.delete(row)
            continue
        if row is None:
            db.add(UserToolSetting(user_id=user_id, tool_key=key, enabled=False))
        else:
            row.enabled = False

    await db.commit()
    logger.info("用户 %s 更新了工具开关：%s", user_id, sorted(items))
    payload = await list_payload(db, user_id)
    payload["message"] = MESSAGE_SAVED
    return payload
