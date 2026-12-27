from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class SchemaMeta(Base):
    """2.0 启动隔离的单一事实行：release / namespace / schema_version。

    初始迁移写入 ``release='2.0', namespace='atoms2', schema_version=1``，
    启动时与 ``APP_RELEASE`` / ``APP_DATA_NAMESPACE`` 逐字段比对，不一致拒绝启动
    （见 ADR-0050）。该表只允许一行，作为「库身份」的锚点。
    """

    __tablename__ = "schema_meta"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    release: Mapped[str] = mapped_column(String(16), nullable=False)
    namespace: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
