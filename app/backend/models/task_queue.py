"""Phase 12：进程内任务队列的持久化记录。

队列本身运行在进程内（不引入 Redis/Celery 等中间件），但每条记录落 PostgreSQL，
保证进程重启后仍能看到 queued 任务并按原顺序继续执行；running 任务在启动时
统一标记为 failed（原因 WORKER_RESTARTED），不承诺断点续跑。

所有查询必须同时带 ``user_id + project_id``，越权与不存在统一返回 404。
"""
import json
from datetime import datetime as PyDateTime
from typing import Any, Dict, Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class TaskQueueItem(Base):
    __tablename__ = "task_queue_items"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    #: 生成阶段：plan / outline / artifact。
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    #: queued / running / succeeded / failed / cancelled，转换由 services.task_queue_state 统一守卫。
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    #: 仅对 queued 生效；paused=true 时调度器跳过，恢复后沿用原 position。
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: 排队顺序（0 起，仅在同项目 queued 项之间重排时归一化）。
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: 请求参数 JSON（与对应 Pydantic 请求模型一致，不含密钥）。
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    #: 执行结果摘要 JSON（例如 message_id / version_id / preview_url），不存完整 HTML。
    result: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    error_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    enqueued_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    started_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now)

    def payload_dict(self) -> Dict[str, Any]:
        return _loads_dict(self.payload)

    def result_dict(self) -> Dict[str, Any]:
        return _loads_dict(self.result)


def _loads_dict(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
