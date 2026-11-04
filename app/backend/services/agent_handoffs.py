"""Phase 5 ③：Agent 交接记录的写入、审批状态流转与只读查询。

写入约定：
- 只在 ``APP_MULTI_AGENT_ENABLED`` 打开时由编排器调用；关闭时本模块不产生任何写入。
- 阶段成功与失败都会写一条记录（含角色、阶段、状态、产物摘要、错误码与耗时）。
- 每条记录立即提交：provider 抛错后外层事务回滚，失败记录仍需保留用于审计。

审批约定（复用现有 plan 确认机制，不新增 UI）：
- plan 阶段成功 → 该记录置为 ``awaiting_approval``；
- outline / artifact 开始（用户已确认计划）→ 同用户同项目下等待中的记录置为 ``approved``；
- 等待超过 ``APP_AGENT_APPROVAL_TIMEOUT_MINUTES``（默认 1440 分钟）的记录先置为
  ``expired`` 并写 ``AGENT_APPROVAL_EXPIRED``，**仅审计、不阻断生成**——与现有
  “计划保存后可随时继续生成”的行为保持一致。
"""
import json
import logging
import os
from datetime import datetime as PyDateTime
from datetime import timedelta
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from models.agent_handoffs import AgentHandoff

logger = logging.getLogger(__name__)

STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_AWAITING_APPROVAL = "awaiting_approval"
STATUS_APPROVED = "approved"
STATUS_EXPIRED = "expired"

#: 审批等待上限（分钟）；超时只做审计标记，不阻断后续生成。
APPROVAL_TIMEOUT_FLAG = "APP_AGENT_APPROVAL_TIMEOUT_MINUTES"
DEFAULT_APPROVAL_TIMEOUT_MINUTES = 1440

#: seq 冲突后的最大重试次数；同 run 并发写入时由数据库唯一约束兜底。
SEQ_MAX_RETRIES = 20
UNIQUE_RUN_SEQ = "uq_agent_handoffs_run_seq"


def approval_timeout_minutes() -> int:
    """读取审批超时配置；非法值回退默认，负数按 0 处理。"""
    raw = os.environ.get(APPROVAL_TIMEOUT_FLAG, "")
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return DEFAULT_APPROVAL_TIMEOUT_MINUTES


async def _next_seq(db: AsyncSession, run_id: str) -> int:
    latest = await db.scalar(
        select(func.max(AgentHandoff.seq)).where(AgentHandoff.run_id == run_id)
    )
    return int(latest or 0) + 1


class HandoffRecorder:
    """一次构建（run）内的交接记录器，绑定 user_id / project_id / run_id。"""

    def __init__(self, db: AsyncSession, *, user_id: str, project_id: int, run_id: str):
        self.db = db
        self.user_id = user_id
        self.project_id = project_id
        self.run_id = run_id

    async def _commit_quietly(self) -> None:
        # 交接记录属于观测能力：写入失败只记日志，绝不覆盖业务结果或原始异常。
        try:
            await self.db.commit()
        except Exception:  # noqa: BLE001
            logger.warning(
                "写入 Agent 交接记录失败：user=%s project=%s run=%s",
                self.user_id,
                self.project_id,
                self.run_id,
                exc_info=True,
            )
            try:
                await self.db.rollback()
            except Exception:  # noqa: BLE001
                pass

    async def record(
        self,
        *,
        stage: str,
        status: str,
        from_role: Optional[str] = None,
        to_role: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
        error_code: Optional[str] = None,
        duration_ms: Optional[int] = None,
    ) -> Optional[AgentHandoff]:
        payload_json = (
            json.dumps(payload, ensure_ascii=False) if payload is not None else None
        )
        # seq 由「读 max + 1」计算，并发时可能撞唯一约束 uq_agent_handoffs_run_seq。
        # 最终正确性交给数据库：INSERT ... ON CONFLICT DO NOTHING + 取回 id，
        # 冲突则重新取 max 重试，不依赖调用方串行。
        for _ in range(SEQ_MAX_RETRIES):
            seq = await _next_seq(self.db, self.run_id)
            stmt = (
                pg_insert(AgentHandoff)
                .values(
                    user_id=self.user_id,
                    project_id=self.project_id,
                    run_id=self.run_id,
                    seq=seq,
                    from_role=from_role,
                    to_role=to_role,
                    stage=stage,
                    status=status,
                    payload=payload_json,
                    error_code=error_code,
                    duration_ms=duration_ms,
                    created_at=PyDateTime.now(),
                    updated_at=PyDateTime.now(),
                )
                .on_conflict_do_nothing(constraint=UNIQUE_RUN_SEQ)
                .returning(AgentHandoff.id)
            )
            inserted_id = (await self.db.execute(stmt)).scalar_one_or_none()
            if inserted_id is None:
                continue
            await self._commit_quietly()
            return await self.db.get(AgentHandoff, inserted_id)

        logger.warning(
            "Agent 交接记录 seq 重试耗尽：user=%s project=%s run=%s",
            self.user_id,
            self.project_id,
            self.run_id,
        )
        return None

    def _plan_where(self):
        return (
            AgentHandoff.user_id == self.user_id,
            AgentHandoff.project_id == self.project_id,
            AgentHandoff.stage == "plan",
        )

    async def mark_awaiting_approval(self) -> int:
        """把本次 run 已完成的 plan 交接标记为“等待审批”。"""
        result = await self.db.execute(
            update(AgentHandoff)
            .where(*self._plan_where(), AgentHandoff.run_id == self.run_id, AgentHandoff.status == STATUS_COMPLETED)
            .values(status=STATUS_AWAITING_APPROVAL, updated_at=PyDateTime.now())
        )
        await self._commit_quietly()
        return int(result.rowcount or 0)

    async def approve_pending(self, *, timeout_minutes: Optional[int] = None) -> Dict[str, int]:
        """在后续阶段开始时结算审批：先超时归档，再把剩余等待记录置为已通过。

        只按 user_id + project_id 过滤（plan 与 outline/artifact 可能属于不同
        build 会话）；不按 run_id 过滤，否则用户确认计划后另开会话将无法标记。
        """
        timeout = approval_timeout_minutes() if timeout_minutes is None else max(0, timeout_minutes)
        now = PyDateTime.now()
        cutoff = now - timedelta(minutes=timeout)
        base = (*self._plan_where(), AgentHandoff.status == STATUS_AWAITING_APPROVAL)

        expired = await self.db.execute(
            update(AgentHandoff)
            .where(*base, AgentHandoff.created_at < cutoff)
            .values(
                status=STATUS_EXPIRED,
                error_code=error_codes.AGENT_APPROVAL_EXPIRED,
                updated_at=now,
            )
        )
        approved = await self.db.execute(
            update(AgentHandoff)
            .where(*base)
            .values(status=STATUS_APPROVED, updated_at=now)
        )
        await self._commit_quietly()
        return {
            "expired": int(expired.rowcount or 0),
            "approved": int(approved.rowcount or 0),
        }


async def list_handoffs(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    run_id: Optional[str] = None,
    limit: int = 50,
) -> List[AgentHandoff]:
    """只读查询：始终按 user_id + project_id 过滤，返回按写入顺序排列的记录。"""
    stmt = select(AgentHandoff).where(
        AgentHandoff.user_id == user_id,
        AgentHandoff.project_id == project_id,
    )
    if run_id:
        stmt = stmt.where(AgentHandoff.run_id == run_id)
    rows = (
        await db.execute(stmt.order_by(AgentHandoff.id.desc()).limit(limit))
    ).scalars().all()
    return list(reversed(rows))


def serialize_handoff(row: AgentHandoff) -> Dict[str, Any]:
    """把 ORM 行转成响应结构；payload 还原为对象，不外泄原始 JSON 字符串。"""
    try:
        payload = json.loads(row.payload) if row.payload else {}
    except (TypeError, json.JSONDecodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    return {
        "id": row.id,
        "run_id": row.run_id,
        "seq": row.seq,
        "from_role": row.from_role,
        "to_role": row.to_role,
        "stage": row.stage,
        "status": row.status,
        "payload": payload,
        "error_code": row.error_code,
        "duration_ms": row.duration_ms,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
