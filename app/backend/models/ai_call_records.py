"""AI 调用留档：每次模型往返一行，默认只留摘要。

字段口径（见 ADR-0055）：
- 定位：时间、user_id / project_id / build_id / iteration_id / stage；
- 供应商：provider、model；
- 计量：duration_ms、prompt/completion/total tokens（供应商未返回时留 NULL，不伪造 0）；
- 结果：error_code（成功为 NULL）；
- 内容：输入/输出各自的截断摘要 + sha256 + 原始长度；工具名与参数摘要；
- 全文：默认不存；按 build 打开开关时才写入 ``input_full`` / ``output_full``，
  且写入前必须过 ``core.log_redaction`` 的脱敏规则。
"""

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class AiCallRecord(Base):
    __tablename__ = "ai_call_records"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    created_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )
    user_id: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    project_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    build_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    iteration_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stage: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    provider: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    duration_ms: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    input_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    input_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    input_length: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    output_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    output_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    output_length: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tool_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    tool_args_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    full_text: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    input_full: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    output_full: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
