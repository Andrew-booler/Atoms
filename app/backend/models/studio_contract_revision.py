from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class StudioContractRevision(Base):
    """契约变更审计：谁、何时、改了什么、来源是手动编辑还是生成。

    只记录结构化差异，不复制整份契约；契约本身仍随版本行（``outline_json``）
    与 Iteration 保存（见产物工作区与版本快照设计 §1.3、ADR-0048）。
    """

    __tablename__ = "studio_contract_revisions"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    version_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    iteration_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    #: 变更来源：manual_edit（手动编辑契约 patch）/ generation（生成链路）。
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 操作者类型：user（用户手动）/ generator（生成链路）。
    actor: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 结构化差异 JSON：[{op, section, key, before, after}]。
    changes_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
