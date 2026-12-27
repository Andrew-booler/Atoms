from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class WorkspaceRepairs(Base):
    """仓库与数据库不一致时的检测与修复审计（只检测与最小修复，不自动删除）。

    动作覆盖孤儿提交登记、指针失效修复、快照缺失标记、恢复指针不一致等，
    每次对账动作写一行，供运维与前端提示回溯（见产物工作区与版本快照设计 §1.7）。
    """

    __tablename__ = "workspace_repairs"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    version_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    details: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
