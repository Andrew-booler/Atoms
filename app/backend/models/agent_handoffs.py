"""Agent 角色交接记录（Phase 5）。

一次多 Agent 构建按 ``run_id`` 归组（沿用构建的 build_id，无 build_id 时由
编排器生成），``seq`` 在 run 内递增。记录只保存角色、阶段、状态与产物摘要
（不保存完整 HTML/密钥），用于审计与阶段审批。``user_id`` 用于多租户隔离。
"""
from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class AgentHandoff(Base):
    __tablename__ = "agent_handoffs"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_agent_handoffs_run_seq"),
        {"extend_existing": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    run_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    from_role: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    to_role: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    stage: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    #: 该阶段本次交接的耗时（毫秒）；审批类记录或历史数据可能为空。
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now
    )
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now
    )
