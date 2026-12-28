from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class AcceptanceDecision(Base):
    """Phase 19：验收失败后的终态决策审计。

    只记录“用户选择了什么”与原因，不复制报告正文；报告仍由
    ``acceptance_reports`` 保存。``risk_publish`` 表示用户显式确认后
    把未通过验收的版本设为项目当前版本，必须可追溯。
    """

    __tablename__ = "acceptance_decisions"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    version_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    #: 决策所依据的验收报告；历史数据缺失时为空。
    report_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    #: keep / manual_fix / risk_publish / confirm_unverified
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now)
