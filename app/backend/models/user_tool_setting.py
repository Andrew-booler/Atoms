"""用户级工具开关：只在用户显式关闭工具时落一条覆盖记录。

默认行为继承部署级配置（``APP_TOOL_DISABLED_TOOLS``）与工具注册表；
表里没有记录即视为启用，因此删除记录等价于恢复默认。
所有查询必须同时带 ``user_id``，避免跨用户读取或改写开关。
"""
from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class UserToolSetting(Base):
    __tablename__ = "user_tool_settings"
    __table_args__ = (
        UniqueConstraint("user_id", "tool_key", name="uq_user_tool_settings_user_tool"),
        Index("ix_user_tool_settings_user_id", "user_id"),
        {"extend_existing": True},
    )

    #: 主键自带索引，不再额外声明 index=True，避免与迁移产生无意义的索引差异。
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    #: 工具注册表里的唯一键，例如 ``project_overview``。
    tool_key: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true")
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now
    )
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now
    )
