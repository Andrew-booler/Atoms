"""Phase 5：CheckpointStore 协议与内部数据库实现（可替换为 LangGraph）。

- ``APP_STUDIO_CHECKPOINT_ENABLED`` 关闭（默认）时路由不创建 store、不读写
  ``studio_iteration_steps``，行为与旧版完全一致。
- 开启时由编排器在 plan / questions / outline / artifact / review 边界调用
  ``begin`` / ``succeed`` / ``fail``，每条记录立即提交用于恢复审计。
- 恢复选择只看「已完成且数据齐全」的阶段，重复恢复由调用方按
  ``iteration.result_version_id`` 做幂等判断。
"""
import json
import logging
import os
from typing import Any, Dict, List, Optional, Protocol, Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.studio_iteration_steps import (
    STAGE_ARTIFACT,
    STAGE_OUTLINE,
    STAGE_PLAN,
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_RUNNING,
    StudioIterationStep,
)

logger = logging.getLogger(__name__)

CHECKPOINT_FLAG = "APP_STUDIO_CHECKPOINT_ENABLED"

#: 生成主链路；恢复时按此顺序寻找第一个未完成阶段。
RESUME_ORDER = (STAGE_PLAN, STAGE_OUTLINE, STAGE_ARTIFACT)

#: 未包装成 AppError 时的阶段错误码，与路由对外返回保持一致。
STAGE_FAILURE_CODES = {
    STAGE_PLAN: "STUDIO_PLAN_FAILED",
    STAGE_OUTLINE: "STUDIO_OUTLINE_FAILED",
    STAGE_ARTIFACT: "STUDIO_ARTIFACT_FAILED",
}


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def is_checkpoint_enabled() -> bool:
    """是否启用内部 checkpoint（默认关闭，等价于旧版行为）。"""
    return _env_enabled(CHECKPOINT_FLAG, False)


def _dumps(payload: Optional[Dict[str, Any]]) -> Optional[str]:
    if payload is None:
        return None
    return json.dumps(payload, ensure_ascii=False)


def _loads(raw: Optional[str]) -> Optional[Dict[str, Any]]:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def resume_stage(
    steps: Sequence[Any],
    *,
    has_plan: bool,
    has_outline: bool,
    has_version: bool,
) -> Optional[str]:
    """恢复选择：返回下一个要执行的阶段；None 表示已全部完成（幂等短路）。

    ``steps`` 只需提供 ``stage`` 与 ``status`` 属性（便于单测传轻量对象）。
    """
    completed = {
        str(getattr(step, "stage", ""))
        for step in steps
        if getattr(step, "status", "") == STATUS_COMPLETED
    }
    readiness = {
        STAGE_PLAN: has_plan,
        STAGE_OUTLINE: has_outline,
        STAGE_ARTIFACT: has_version,
    }
    for stage in RESUME_ORDER:
        if stage not in completed or not readiness[stage]:
            return stage
    return None


class CheckpointStore(Protocol):
    """编排器依赖的最小接口；后续可用 LangGraph checkpointer 替换实现。"""

    async def begin(self, stage: str, payload: Optional[Dict[str, Any]] = None) -> None:
        ...

    async def succeed(self, stage: str, payload: Optional[Dict[str, Any]] = None) -> None:
        ...

    async def fail(
        self,
        stage: str,
        *,
        error_code: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        ...

    async def latest(self, stage: str) -> Optional[Any]:
        ...

    async def steps(self) -> List[Any]:
        ...


class DbCheckpointStore:
    """绑定 user_id / project_id / iteration_id 的数据库实现。"""

    def __init__(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        project_id: int,
        iteration_id: Optional[int],
    ):
        self.db = db
        self.user_id = user_id
        self.project_id = project_id
        self.iteration_id = iteration_id

    @property
    def active(self) -> bool:
        return self.iteration_id is not None

    def _scope(self) -> List[Any]:
        return [
            StudioIterationStep.user_id == self.user_id,
            StudioIterationStep.project_id == self.project_id,
            StudioIterationStep.iteration_id == self.iteration_id,
        ]

    async def _commit_quietly(self) -> None:
        try:
            await self.db.commit()
        except Exception:  # noqa: BLE001 - checkpoint 属观测能力，不得覆盖业务结果
            logger.warning(
                "写入 checkpoint 失败：user=%s project=%s iteration=%s",
                self.user_id,
                self.project_id,
                self.iteration_id,
                exc_info=True,
            )
            try:
                await self.db.rollback()
            except Exception:  # noqa: BLE001
                pass

    async def _refresh(self, row: StudioIterationStep) -> StudioIterationStep:
        await self._commit_quietly()
        refreshed = await self.db.get(StudioIterationStep, row.id)
        return refreshed or row

    async def latest(self, stage: str) -> Optional[StudioIterationStep]:
        if not self.active:
            return None
        result = await self.db.execute(
            select(StudioIterationStep)
            .where(*self._scope(), StudioIterationStep.stage == stage)
            .order_by(StudioIterationStep.attempt.desc(), StudioIterationStep.id.desc())
            .limit(1)
        )
        return result.scalars().first()

    async def steps(self) -> List[StudioIterationStep]:
        if not self.active:
            return []
        result = await self.db.execute(
            select(StudioIterationStep)
            .where(*self._scope())
            .order_by(StudioIterationStep.id.asc())
        )
        return list(result.scalars().all())

    async def begin(self, stage: str, payload: Optional[Dict[str, Any]] = None) -> None:
        if not self.active:
            return
        latest = await self.latest(stage)
        if latest is not None and latest.status == STATUS_RUNNING:
            return
        row = StudioIterationStep(
            user_id=self.user_id,
            project_id=self.project_id,
            iteration_id=self.iteration_id,
            stage=stage,
            status=STATUS_RUNNING,
            payload_json=_dumps(payload),
            attempt=(latest.attempt if latest is not None else 0) + 1,
        )
        self.db.add(row)
        await self._refresh(row)

    async def succeed(self, stage: str, payload: Optional[Dict[str, Any]] = None) -> None:
        if not self.active:
            return
        row = await self.latest(stage)
        if row is None:
            row = StudioIterationStep(
                user_id=self.user_id,
                project_id=self.project_id,
                iteration_id=self.iteration_id,
                stage=stage,
                status=STATUS_COMPLETED,
                attempt=1,
            )
            self.db.add(row)
        row.status = STATUS_COMPLETED
        row.error_code = None
        if payload is not None:
            row.payload_json = _dumps(payload)
        await self._refresh(row)

    async def fail(
        self,
        stage: str,
        *,
        error_code: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not self.active:
            return
        row = await self.latest(stage)
        if row is None:
            row = StudioIterationStep(
                user_id=self.user_id,
                project_id=self.project_id,
                iteration_id=self.iteration_id,
                stage=stage,
                status=STATUS_FAILED,
                attempt=1,
                error_code=error_code,
                payload_json=_dumps(payload),
            )
            self.db.add(row)
        else:
            row.status = STATUS_FAILED
            row.error_code = error_code
            if payload is not None:
                row.payload_json = _dumps(payload)
        await self._refresh(row)

    async def attach_version(self, version_id: int) -> None:
        """artifact 步骤只引用版本号，不重复存整份 HTML。"""
        if not self.active:
            return
        row = await self.latest(STAGE_ARTIFACT)
        payload = _loads(row.payload_json) if row is not None else None
        payload = dict(payload or {})
        payload["version_id"] = version_id
        if row is None:
            row = StudioIterationStep(
                user_id=self.user_id,
                project_id=self.project_id,
                iteration_id=self.iteration_id,
                stage=STAGE_ARTIFACT,
                status=STATUS_COMPLETED,
                attempt=1,
            )
            self.db.add(row)
        row.payload_json = _dumps(payload)
        await self._refresh(row)

    async def clear(self) -> None:
        """清理某个 iteration 的全部步骤（重试前重置或数据清理时使用）。"""
        if not self.active:
            return
        await self.db.execute(delete(StudioIterationStep).where(*self._scope()))
        await self._commit_quietly()

    def payload_of(self, row: Any) -> Optional[Dict[str, Any]]:
        return _loads(getattr(row, "payload_json", None))
