"""Phase 18 范围 8：历史版本回填。

只为缺失 ``iteration_id`` 的版本补建 Iteration 与版本扩展字段，已关联的版本
一律跳过，保证重复执行幂等。需求原文、计划等未落库字段留空；功能快照不从
Outline 推导，也不调用模型补算。
"""
from typing import Any, Dict, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.studio_iterations import StudioIteration
from models.studio_versions import Studio_versions


def infer_change_kind(version: Any) -> str:
    """按可观察字段确定性归类：首版 initial，有修改意见 revision，其余 feature。"""
    if version.internal_version_no == 1:
        return "initial"
    if (version.revision_note or "").strip():
        return "revision"
    return "feature"


def iteration_fields(
    version: Any,
    previous: Optional[Any],
    iteration_no: int,
) -> Dict[str, Any]:
    """构造回填 Iteration；找不到的字段保持空值。"""
    return {
        "iteration_no": iteration_no,
        "change_kind": infer_change_kind(version),
        "generation_mode": version.generation_mode or "full",
        "requirement": "",
        "revision_note": version.revision_note,
        "plan_json": None,
        "outline_json": version.outline_json,
        "parent_version_id": version.parent_version_id
        or (previous.id if previous is not None else None),
        "result_version_id": version.id,
        "summary": None,
        "context_manifest": None,
        # 历史版本没有快照就保持为空，由详情页显式标记“无快照”。
        "feature_snapshot": None,
    }


class StudioBackfillService:
    """按项目回填历史版本；只处理缺失 iteration_id 的版本。"""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def backfill_project(self, *, user_id: str, project_id: int) -> Dict[str, int]:
        versions = (
            await self.db.execute(
                select(Studio_versions)
                .where(
                    Studio_versions.user_id == user_id,
                    Studio_versions.project_id == project_id,
                )
                .order_by(Studio_versions.internal_version_no.asc())
            )
        ).scalars().all()
        missing = [version for version in versions if version.iteration_id is None]
        skipped = len(versions) - len(missing)
        if not missing:
            return {"scanned": len(versions), "created": 0, "skipped": skipped}

        previous_by_id: Dict[int, Optional[Studio_versions]] = {}
        previous: Optional[Studio_versions] = None
        for version in versions:
            previous_by_id[version.id] = previous
            previous = version

        next_no = int(
            await self.db.scalar(
                select(func.max(StudioIteration.iteration_no)).where(
                    StudioIteration.user_id == user_id,
                    StudioIteration.project_id == project_id,
                )
            )
            or 0
        ) + 1

        created = 0
        for version in missing:
            fields = iteration_fields(version, previous_by_id.get(version.id), next_no)
            iteration = StudioIteration(
                user_id=user_id,
                project_id=project_id,
                **fields,
            )
            self.db.add(iteration)
            await self.db.flush()
            version.iteration_id = iteration.id
            if version.parent_version_id is None and fields["parent_version_id"] is not None:
                version.parent_version_id = fields["parent_version_id"]
            if not version.change_kind:
                version.change_kind = fields["change_kind"]
            if not version.generation_mode:
                version.generation_mode = fields["generation_mode"]
            created += 1
            next_no += 1

        await self.db.flush()
        return {"scanned": len(versions), "created": created, "skipped": skipped}
