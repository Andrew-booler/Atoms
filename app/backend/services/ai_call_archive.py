"""AI 调用留档：阶段级采集、摘要脱敏、全文开关与保留期清理。

设计取舍（见 ADR-0055）：
- 采集沿用 ``services.ai_usage`` 的 ContextVar 形态：调用点只负责给"这次往返"
  的原始文本与用量，摘要/哈希/长度在采集时算完，阶段结束时一次性落库，
  不在内存里长期保留提示词全文。
- 默认只存摘要：``input_summary``/``output_summary`` 是脱敏后截断的 200 字，
  外加原文字节级 sha256 与原始长度；正文列 ``input_full``/``output_full`` 默认为空。
- 全文开关按 build 粒度：``APP_AI_CALL_FULL_TEXT_BUILDS`` 取 ``*`` 或逗号分隔的
  build_id；打开时落库前仍过 ``core.log_redaction`` 的既有脱敏规则。
- 保留期：``APP_AI_CALL_RETENTION_DAYS``（默认 30 天，``0`` 或负数表示不自动清理），
  由启动自检调用 ``cleanup_expired`` 按天删除过期行，避免表无限增长。
"""

from __future__ import annotations

import contextvars
import hashlib
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from core.log_redaction import redact_sensitive_text
from models.ai_call_records import AiCallRecord

FULL_TEXT_BUILDS_FLAG = "APP_AI_CALL_FULL_TEXT_BUILDS"
RETENTION_DAYS_FLAG = "APP_AI_CALL_RETENTION_DAYS"
DEFAULT_RETENTION_DAYS = 30

#: 摘要长度上限；够定位"这次输入是什么"，又不至于把业务文本整段搬进库。
SUMMARY_MAX_CHARS = 200
#: 工具参数摘要上限；参数通常是小 JSON，超长只留前缀。
TOOL_ARGS_MAX_CHARS = 500


@dataclass
class _StageScope:
    """一次阶段内的采集上下文：定位字段固定，调用逐条追加。"""

    stage: str
    user_id: str
    project_id: Optional[int] = None
    build_id: Optional[str] = None
    iteration_id: Optional[int] = None
    full_text: bool = False
    entries: List[Dict[str, Any]] = field(default_factory=list)


_scope: contextvars.ContextVar[Optional[_StageScope]] = contextvars.ContextVar(
    "ai_call_archive_scope", default=None
)


def full_text_builds() -> frozenset[str]:
    raw = os.environ.get(FULL_TEXT_BUILDS_FLAG, "")
    return frozenset(item.strip() for item in raw.split(",") if item.strip())


def is_full_text_enabled(build_id: Optional[str]) -> bool:
    """该构建是否开启全文留档；未配置时一律关闭（默认只存摘要）。"""
    configured = full_text_builds()
    if not configured:
        return False
    if "*" in configured:
        return True
    return bool(build_id) and build_id in configured


def configured_retention_days() -> int:
    """保留天数；非法或缺失回退默认值，非正值表示不自动清理。"""
    raw = os.environ.get(RETENTION_DAYS_FLAG, "")
    try:
        return int(raw)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def summarize_text(text: Optional[str], *, keep_full: bool = False) -> Dict[str, Any]:
    """把原始文本压成 (摘要, sha256, 长度[, 脱敏全文])。

    sha256 与原长度按**原始文本**计算，便于判断两次调用输入是否一致；
    摘要与全文列都是脱敏后的内容，不落明文凭据。
    """
    if text is None or text == "":
        return {"summary": None, "sha256": None, "length": None, "full": None}
    raw = str(text)
    # 复用日志脱敏：DB URL、Authorization、key/secret/password、供应商明文 key 前缀。
    redacted = redact_sensitive_text(raw)
    return {
        "summary": _clip(redacted, SUMMARY_MAX_CHARS),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(),
        "length": len(raw),
        "full": redacted if keep_full else None,
    }


def _int_or_none(value: Any) -> Optional[int]:
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def _usage_field(usage: Any, name: str) -> Any:
    if usage is None:
        return None
    if isinstance(usage, dict):
        return usage.get(name)
    return getattr(usage, name, None)


def begin_stage(
    stage: str,
    *,
    user_id: Optional[str],
    project_id: Optional[int] = None,
    build_id: Optional[str] = None,
    iteration_id: Optional[int] = None,
) -> Optional[contextvars.Token]:
    """开始采集一个阶段；没有 user_id 时不采集（留档必须能定位到人）。"""
    if not user_id:
        return None
    scope = _StageScope(
        stage=stage,
        user_id=user_id,
        project_id=project_id,
        build_id=build_id,
        iteration_id=iteration_id,
        full_text=is_full_text_enabled(build_id),
    )
    return _scope.set(scope)


def record_call(
    *,
    provider: Optional[str],
    model: Optional[str],
    duration_ms: Optional[int] = None,
    usage: Any = None,
    input_text: Optional[str] = None,
    output_text: Optional[str] = None,
    error_code: Optional[str] = None,
    tool_name: Optional[str] = None,
    tool_args: Optional[str] = None,
) -> None:
    """记录一次模型往返；未在阶段内（无 ContextVar）时为空操作。

    相位：正常返回与抛错都要各记一条，错误只留 ``error_code``（异常类型名），
    不写堆栈正文。
    """
    scope = _scope.get()
    if scope is None:
        return

    prompt = summarize_text(input_text, keep_full=scope.full_text)
    output = summarize_text(output_text, keep_full=scope.full_text)
    tool_args_summary = (
        _clip(redact_sensitive_text(tool_args), TOOL_ARGS_MAX_CHARS) if tool_args else None
    )
    scope.entries.append(
        {
            "stage": scope.stage,
            "user_id": scope.user_id,
            "project_id": scope.project_id,
            "build_id": scope.build_id,
            "iteration_id": scope.iteration_id,
            "provider": provider,
            "model": model,
            "duration_ms": _int_or_none(duration_ms),
            "prompt_tokens": _int_or_none(_usage_field(usage, "prompt_tokens")),
            "completion_tokens": _int_or_none(_usage_field(usage, "completion_tokens")),
            "total_tokens": _int_or_none(_usage_field(usage, "total_tokens")),
            "error_code": error_code,
            "input_summary": prompt["summary"],
            "input_sha256": prompt["sha256"],
            "input_length": prompt["length"],
            "output_summary": output["summary"],
            "output_sha256": output["sha256"],
            "output_length": output["length"],
            "tool_name": tool_name,
            "tool_args_summary": tool_args_summary,
            "full_text": bool(scope.full_text and (prompt["full"] or output["full"])),
            "input_full": prompt["full"],
            "output_full": output["full"],
        }
    )


def finish_stage(token: Optional[contextvars.Token]) -> List[Dict[str, Any]]:
    """结束采集并返回本阶段全部记录；没有采集时返回空列表。"""
    if token is None:
        return []
    scope = _scope.get()
    entries = list(scope.entries) if scope is not None else []
    _scope.reset(token)
    return entries


def provider_of_usage(usage: Any) -> Optional[str]:
    """供应商降级后实际服务方：优先取 usage 里回报的 provider。"""
    return _usage_field(usage, "provider")


async def save_calls(db: AsyncSession, entries: Iterable[Dict[str, Any]]) -> int:
    """把阶段内逐次调用落库；由调用方负责提交事务。"""
    rows = [AiCallRecord(**entry) for entry in entries]
    if not rows:
        return 0
    db.add_all(rows)
    await db.flush()
    return len(rows)


async def cleanup_expired(
    db: AsyncSession,
    *,
    now: Optional[datetime] = None,
    retention_days: Optional[int] = None,
) -> int:
    """删除超过保留期的留档，返回删除行数；保留期非正数时不做任何删除。

    不提交事务，由调用方决定提交时机。
    """
    days = configured_retention_days() if retention_days is None else int(retention_days)
    if days <= 0:
        return 0
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    result = await db.execute(delete(AiCallRecord).where(AiCallRecord.created_at < cutoff))
    await db.flush()
    return int(result.rowcount or 0)


__all__ = [
    "DEFAULT_RETENTION_DAYS",
    "FULL_TEXT_BUILDS_FLAG",
    "RETENTION_DAYS_FLAG",
    "SUMMARY_MAX_CHARS",
    "begin_stage",
    "cleanup_expired",
    "configured_retention_days",
    "finish_stage",
    "full_text_builds",
    "is_full_text_enabled",
    "provider_of_usage",
    "record_call",
    "save_calls",
    "summarize_text",
]
