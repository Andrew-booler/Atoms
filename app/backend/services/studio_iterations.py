"""Phase 18：Iteration 持久化服务。

本模块只负责变更单的落库、按用户/项目隔离的查询与结果版本回写；不组装上下文、
不调用模型、不修改产物。调用方负责事务边界，通常在一次 `/changes` 请求内把
Iteration、Version 与 Message 一并提交。
"""
from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.studio_iterations import (
    CHANGE_KIND_FEATURE,
    CHANGE_KIND_INITIAL,
    CHANGE_KIND_MANUAL_EDIT,
    CHANGE_KIND_REVISION,
    CHANGE_KINDS,
    GENERATION_MODES,
    StudioIteration,
    dumps_json,
)


def classify_change_kind(
    *,
    base_version_id: Optional[int] = None,
    revision_note: Optional[str] = None,
    manual_edit: bool = False,
) -> str:
    """按固定优先级判定变更类型：manual_edit > revision > feature > initial。"""
    if manual_edit:
        return CHANGE_KIND_MANUAL_EDIT
    if revision_note and revision_note.strip():
        return CHANGE_KIND_REVISION
    if base_version_id is not None:
        return CHANGE_KIND_FEATURE
    return CHANGE_KIND_INITIAL


def version_fields(iteration: StudioIteration) -> Dict[str, Any]:
    """返回写入 ``studio_versions`` 的 Iteration 关联字段，供生成链路复用。"""
    return {
        "iteration_id": iteration.id,
        "parent_version_id": iteration.parent_version_id,
        "outline_json": iteration.outline_json,
        "revision_note": iteration.revision_note,
        "feature_snapshot": iteration.feature_snapshot,
        "change_kind": iteration.change_kind,
        "generation_mode": iteration.generation_mode,
    }


class StudioIterationsService:
    """Iteration 的持久化与隔离查询。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _next_iteration_no(self, *, user_id: str, project_id: int) -> int:
        latest = await self.db.scalar(
            select(func.max(StudioIteration.iteration_no)).where(
                StudioIteration.user_id == user_id,
                StudioIteration.project_id == project_id,
            )
        )
        return int(latest or 0) + 1

    async def create_iteration(
        self,
        *,
        user_id: str,
        project_id: int,
        change_kind: str,
        requirement: str,
        generation_mode: str = "full",
        revision_note: Optional[str] = None,
        plan: Optional[Any] = None,
        outline: Optional[Any] = None,
        parent_version_id: Optional[int] = None,
        summary: Optional[str] = None,
        context_manifest: Optional[Any] = None,
        feature_snapshot: Optional[Any] = None,
    ) -> StudioIteration:
        """创建一条 Iteration 并 flush；提交与回滚由调用方负责。"""
        if change_kind not in CHANGE_KINDS:
            raise ValueError(f"不支持的变更类型: {change_kind}")
        if generation_mode not in GENERATION_MODES:
            raise ValueError(f"不支持的生成方式: {generation_mode}")

        iteration = StudioIteration(
            user_id=user_id,
            project_id=project_id,
            iteration_no=await self._next_iteration_no(user_id=user_id, project_id=project_id),
            change_kind=change_kind,
            generation_mode=generation_mode,
            requirement=requirement,
            revision_note=revision_note,
            plan_json=dumps_json(plan),
            outline_json=dumps_json(outline),
            parent_version_id=parent_version_id,
            summary=summary,
            context_manifest=dumps_json(context_manifest),
            feature_snapshot=dumps_json(feature_snapshot),
        )
        self.db.add(iteration)
        await self.db.flush()
        return iteration

    async def get_iteration(
        self,
        iteration_id: int,
        *,
        user_id: str,
        project_id: Optional[int] = None,
    ) -> Optional[StudioIteration]:
        """按 id 查询；必须带 user_id，可选 project_id 进一步收窄。"""
        conditions = [
            StudioIteration.id == iteration_id,
            StudioIteration.user_id == user_id,
        ]
        if project_id is not None:
            conditions.append(StudioIteration.project_id == project_id)
        return await self.db.scalar(select(StudioIteration).where(*conditions))

    async def list_iterations(
        self,
        *,
        user_id: str,
        project_id: int,
        skip: int = 0,
        limit: int = 50,
    ) -> Dict[str, Any]:
        """按项目分页列出 Iteration，新变更单在前。"""
        conditions = [
            StudioIteration.user_id == user_id,
            StudioIteration.project_id == project_id,
        ]
        total = await self.db.scalar(
            select(func.count()).select_from(StudioIteration).where(*conditions)
        )
        rows = (
            await self.db.execute(
                select(StudioIteration)
                .where(*conditions)
                .order_by(StudioIteration.iteration_no.desc())
                .offset(skip)
                .limit(limit)
            )
        ).scalars().all()
        return {
            "items": list(rows),
            "total": int(total or 0),
            "skip": skip,
            "limit": limit,
        }

    async def latest_iteration(
        self, *, user_id: str, project_id: int
    ) -> Optional[StudioIteration]:
        """返回项目下最新一条 Iteration，用于上下文组装与版本追溯。"""
        return await self.db.scalar(
            select(StudioIteration)
            .where(
                StudioIteration.user_id == user_id,
                StudioIteration.project_id == project_id,
            )
            .order_by(StudioIteration.iteration_no.desc())
            .limit(1)
        )

    async def set_result_version(
        self,
        iteration_id: int,
        version_id: int,
        *,
        user_id: str,
        project_id: int,
    ) -> Optional[StudioIteration]:
        """回写结果版本；越权或不存在返回 None，由路由层统一转 404。"""
        iteration = await self.get_iteration(
            iteration_id, user_id=user_id, project_id=project_id
        )
        if iteration is None:
            return None
        iteration.result_version_id = version_id
        await self.db.flush()
        return iteration

    async def update_iteration(
        self,
        iteration_id: int,
        *,
        user_id: str,
        project_id: int,
        **fields: Any,
    ) -> Optional[StudioIteration]:
        """更新已存在的变更单；用于计划阶段预建、产物阶段回填同一 Iteration。"""
        iteration = await self.get_iteration(
            iteration_id, user_id=user_id, project_id=project_id
        )
        if iteration is None:
            return None
        json_fields = {
            "plan": "plan_json",
            "outline": "outline_json",
            "context_manifest": "context_manifest",
            "feature_snapshot": "feature_snapshot",
        }
        for key, value in fields.items():
            if key in json_fields:
                setattr(iteration, json_fields[key], dumps_json(value))
            elif hasattr(iteration, key):
                setattr(iteration, key, value)
        await self.db.flush()
        return iteration
