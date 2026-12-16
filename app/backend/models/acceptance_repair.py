from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class AcceptanceRepair(Base):
    """Phase 20：一次定向修复尝试的审计记录。

    保存定位结论、补丁目标、轮次与结果，不保存父/子 HTML 正文；
    未产生验收报告的轮次（补丁非法、应用失败）同样落库，便于版本详情追溯。
    """

    __tablename__ = "acceptance_repairs"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    iteration_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    version_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    #: 触发本轮修复的失败报告 id；首轮失败报告或上一轮修复后的失败报告。
    base_report_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    #: 第几轮修复（1 或 2）。
    round: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: style / script / section / page。
    target: Mapped[str] = mapped_column(String(16), nullable=False)
    #: planned / applied / generation_failed / invalid_patch / apply_failed /
    #: no_preview / passed / failed / unverified / skipped。
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    #: 修复计划快照（定位结论与最小证据），不含 HTML。
    plan_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    #: 本轮补丁产出的验收报告 id；补丁未应用或未执行时为空。
    result_report_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    #: 短原因（如 patch_invalid、block_not_unique），不含堆栈与绝对路径。
    reason: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now)
