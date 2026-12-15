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
from services import studio_checkpoints, write_tool_confirmations
from services.studio_iterations import StudioIterationsService

router = APIRouter(prefix="/api/v1/tool-confirmations", tags=["tool-confirmations"])


class ConfirmationItem(BaseModel):
    id: int
    project_id: int | None = None
    iteration_id: int | None = None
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
    #: approve 成功后可继续生成的阶段；不满足条件时不提供入口。
    resume_available: bool = False
    stage: str | None = None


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


async def _resume_info(
    db: AsyncSession, user_id: str, item: ConfirmationItem
) -> Dict[str, Any]:
    """approve 后能否继续生成：checkpoint 开启且能算出剩余阶段时才提供入口。"""
    if item.project_id is None or item.iteration_id is None:
        return {"resume_available": False, "stage": None}
    if not studio_checkpoints.is_checkpoint_enabled():
        return {"resume_available": False, "stage": None}
    try:
        iteration = await StudioIterationsService(db).get_iteration(
            item.iteration_id, user_id=user_id, project_id=item.project_id
        )
        if iteration is None:
            return {"resume_available": False, "stage": None}
        store = studio_checkpoints.DbCheckpointStore(
            db,
            user_id=user_id,
            project_id=item.project_id,
            iteration_id=item.iteration_id,
        )
        stage = studio_checkpoints.resume_stage(
            await store.steps(),
            has_plan=iteration.plan_payload() is not None,
            has_outline=iteration.outline_payload() is not None,
            has_version=iteration.result_version_id is not None,
        )
    except Exception:  # noqa: BLE001 - 恢复信息不可用只影响入口展示
        return {"resume_available": False, "stage": None}
    return {"resume_available": stage is not None, "stage": stage}


@router.post("/{confirmation_id}/approve", response_model=ConfirmationActionResponse)
async def approve_confirmation(
    confirmation_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmationActionResponse:
    """确认并执行一次；越权/不存在 404，过期或已决策 409。"""
    payload = await write_tool_confirmations.approve(db, current_user.id, confirmation_id)
    item = ConfirmationItem(**payload)
    message = (
        write_tool_confirmations.MESSAGE_FAILED
        if item.status == write_tool_confirmations.STATUS_FAILED
        else write_tool_confirmations.MESSAGE_APPROVED
    )
    return ConfirmationActionResponse(
        item=item,
        message=message,
        **await _resume_info(db, current_user.id, item),
    )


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
