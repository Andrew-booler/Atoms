"""Phase 5：Iteration 阶段检查点（内部 checkpoint，可替换为 LangGraph）。

每一步记录 ``iteration_id + stage + attempt`` 的状态与恢复所需结构化数据；
同一阶段重试时 attempt 递增，唯一约束保证不会写出重复步骤。
所有查询必须同时带 ``user_id + project_id + iteration_id``，越权与不存在统一 404。
"""
from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base

STAGE_PLAN = "plan"
STAGE_QUESTIONS = "questions"
STAGE_OUTLINE = "outline"
STAGE_ARTIFACT = "artifact"
STAGE_REVIEW = "review"

STAGES = frozenset(
    {STAGE_PLAN, STAGE_QUESTIONS, STAGE_OUTLINE, STAGE_ARTIFACT, STAGE_REVIEW}
)

STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"


class StudioIterationStep(Base):
    __tablename__ = "studio_iteration_steps"
    __table_args__ = (
        UniqueConstraint(
            "iteration_id",
            "stage",
            "attempt",
            name="uq_studio_iteration_steps_iteration_stage_attempt",
        ),
        Index(
            "ix_studio_iteration_steps_scope",
            "user_id",
            "project_id",
            "iteration_id",
            "stage",
        ),
        {"extend_existing": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    iteration_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    #: 阶段：plan / questions / outline / artifact / review。
    stage: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 状态：running / completed / failed。
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 恢复所需的结构化数据；artifact 只存 version_id 引用，不重复存整份 HTML。
    payload_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: 同一 iteration + stage 的重试序号，从 1 开始。
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now
    )
