from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class AcceptanceReport(Base):
    """Phase 19：一次行为验收的结论与最小证据。

    只保存断言、逐条结果与执行器信息，不保存产物 HTML 或截图正文；
    产物正文仍只存在 ``studio_versions.artifact_html``。
    """

    __tablename__ = "acceptance_reports"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    iteration_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    version_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    #: 执行验收时产物入口文件的 sha256；与版本行 content_sha256 对不上即不匹配。
    content_sha256: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    #: passed / failed / unverified / not_applicable
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    assertions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    results_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    runner: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 第几次执行：1 为首轮，2 为回注失败证据后的唯一一次自动重试。
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    #: 重试报告指回首轮报告 id；首轮为空。
    retry_of_report_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    #: 用户显式确认删除的回归断言（含删除原因），用于审计；空数组表示未删除。
    deleted_assertions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now)
