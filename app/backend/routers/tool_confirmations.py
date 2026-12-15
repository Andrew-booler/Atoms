"""写工具确认接口：要求登录，只能看到/处理自己的确认记录。

只返回摘要（工具名、脱敏参数、风险提示），不返回参数原文与执行结果。
"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from dependencies.auth import get_current_user
from schemas.auth import UserResponse
from services import write_tool_confirmations

router = APIRouter(prefix="/api/v1/tool-confirmations", tags=["tool-confirmations"])


class ConfirmationItem(BaseModel):
    id: int
    alias: str
    server: str
    tool: str
    status: str
    risk: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    error_code: str | None = None
    created_at: str | None = None
    expires_at: str | None = None
    decided_at: str | None = None


class ConfirmationListResponse(BaseModel):
    enabled: bool
    items: List[ConfirmationItem] = Field(default_factory=list)


class ConfirmationActionResponse(BaseModel):
    item: ConfirmationItem
    message: str | None = None


@router.get("", response_model=ConfirmationListResponse)
async def list_confirmations(
    project_id: Optional[int] = Query(default=None),
    iteration_id: Optional[int] = Query(default=None),
    status: Optional[str] = Query(default=None),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmationListResponse:
    """最近的确认记录摘要；写工具开关关闭时返回空列表。

    project_id / iteration_id / status 都是可选过滤条件，不传时行为不变。
    """
    return ConfirmationListResponse(
        **await write_tool_confirmations.list_payload(
            db,
            current_user.id,
            project_id=project_id,
            iteration_id=iteration_id,
            status=status,
        )
    )


@router.post("/{confirmation_id}/approve", response_model=ConfirmationActionResponse)
async def approve_confirmation(
    confirmation_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmationActionResponse:
    """确认并执行一次；越权/不存在 404，过期或已决策 409。"""
    item = await write_tool_confirmations.approve(db, current_user.id, confirmation_id)
    message = (
        write_tool_confirmations.MESSAGE_FAILED
        if item["status"] == write_tool_confirmations.STATUS_FAILED
        else write_tool_confirmations.MESSAGE_APPROVED
    )
    return ConfirmationActionResponse(item=ConfirmationItem(**item), message=message)


@router.post("/{confirmation_id}/reject", response_model=ConfirmationActionResponse)
async def reject_confirmation(
    confirmation_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmationActionResponse:
    """拒绝该操作，只改状态不执行。"""
    item = await write_tool_confirmations.reject(db, current_user.id, confirmation_id)
    return ConfirmationActionResponse(
        item=ConfirmationItem(**item),
        message=write_tool_confirmations.MESSAGE_REJECTED,
    )
