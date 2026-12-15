"""用户级工具开关接口：要求登录，开关仅本人可见、仅影响本人调用。"""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from dependencies.auth import get_current_user
from schemas.auth import UserResponse
from schemas.user_tools import UserToolSettingsResponse, UserToolSettingsUpdate
from services import user_tool_settings

router = APIRouter(prefix="/api/v1/user/tools", tags=["user-tools"])


@router.get("", response_model=UserToolSettingsResponse)
async def read_user_tools(
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserToolSettingsResponse:
    """列出可开关工具与当前状态；工具框架关闭时返回空列表。"""
    return UserToolSettingsResponse(
        **await user_tool_settings.list_payload(db, current_user.id)
    )


@router.put("", response_model=UserToolSettingsResponse)
async def update_user_tools(
    data: UserToolSettingsUpdate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> UserToolSettingsResponse:
    """保存开关；未知工具 404、写工具 403、部署级禁用不可单侧打开。"""
    items = {item.key: item.enabled for item in data.tools}
    return UserToolSettingsResponse(
        **await user_tool_settings.update_tools(db, current_user.id, items)
    )
