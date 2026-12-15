"""Phase 6 第八块：写工具确认记录。

- 只记录“模型请求过的写工具”，绝不代表已执行；
- 参数加密存储（复用 ``core.user_ai_crypto``），对外只返回脱敏摘要；
- 幂等键为 ``user_id + request_key``，``request_key`` 由请求上下文、别名与参数哈希派生；
- 状态机：``pending`` → ``approved`` / ``rejected`` / ``failed`` / ``expired``。
"""

from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class ToolConfirmation(Base):
    __tablename__ = "tool_confirmations"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_tool_confirmations_user_request"),
        Index("ix_tool_confirmations_user_status", "user_id", "status"),
        {"extend_existing": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    #: 归属上下文：项目/Iteration/请求标识，全部可为空（非项目类调用）。
    project_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    iteration_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    run_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    #: 幂等键：``run:iteration:alias:params_hash``。
    request_key: Mapped[str] = mapped_column(String(255), nullable=False)
    #: provider 安全别名（``mcp__server__tool``），模型只能通过别名触发。
    alias: Mapped[str] = mapped_column(String(80), nullable=False)
    server: Mapped[str] = mapped_column(String(64), nullable=False)
    tool: Mapped[str] = mapped_column(String(80), nullable=False)
    #: 参数密文与哈希：密文用于 approve 时复算，哈希用于校验参数未被篡改。
    params_cipher: Mapped[str] = mapped_column(Text, nullable=False)
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    #: 脱敏后的参数摘要（JSON 文本），接口只返回它。
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    risk: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    result_cipher: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[PyDateTime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now
    )
