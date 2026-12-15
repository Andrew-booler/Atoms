"""请求级工具开关绑定：让工具列表与手动执行与用户设置保持一致。

只挂在需要感知用户级开关的接口上，避免给全部 studio 路由多加一次查询；
SSE 接口使用 ``get_stream_user``，不适合套用本依赖。
"""
from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from dependencies.auth import get_current_user
from schemas.auth import UserResponse
from services import user_tool_settings


async def scope_user_tool_settings(
    db: AsyncSession = Depends(get_db),
    current_user: UserResponse = Depends(get_current_user),
):
    """在请求生命周期内绑定当前用户的禁用工具；框架关闭时零查询。"""
    async with user_tool_settings.scope_for_user(db, current_user.id):
        yield
