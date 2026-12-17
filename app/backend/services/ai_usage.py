"""阶段级 AI token 用量收集。

用 ContextVar 在单次阶段调用内逐次记录供应商返回的 usage，避免改动
OutputProvider 的接口形状；模拟输出没有 usage 时仍记录一次调用，但所有
token 字段为 None（不伪造 0），由调用方原样落库。
"""
import contextvars
from typing import Any, Dict, List, Optional, Union

UsageLike = Union[Dict[str, Any], object]

_usage: contextvars.ContextVar[Optional[List[Dict[str, Any]]]] = contextvars.ContextVar(
    "studio_ai_usage_entries", default=None
)
_stage: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "studio_ai_usage_stage", default=None
)
_fallbacks: contextvars.ContextVar[List[Dict[str, Any]]] = contextvars.ContextVar(
    "studio_ai_fallbacks", default=[]
)
_budget_limit: contextvars.ContextVar[Optional[int]] = contextvars.ContextVar(
    "studio_ai_budget_limit", default=None
)
_budget_used: contextvars.ContextVar[int] = contextvars.ContextVar(
    "studio_ai_budget_used", default=0
)
#: 进程级预算用于“一次真实验证一个临时实例”的场景，跨请求累计。
_process_budget_limit: Optional[int] = None
_process_budget_used = 0


class BudgetExceededError(RuntimeError):
    """调用前预算不足；调用方必须停止，不得发出请求。"""

    def __init__(self, details: Dict[str, Any]):
        self.details = details
        super().__init__("AI token budget exceeded")


def start_budget(limit_tokens: int) -> None:
    _budget_limit.set(max(0, int(limit_tokens)))
    _budget_used.set(0)


def reset_budget() -> None:
    _budget_limit.set(None)
    _budget_used.set(0)


def start_process_budget(limit_tokens: int) -> None:
    global _process_budget_limit, _process_budget_used
    _process_budget_limit = max(0, int(limit_tokens))
    _process_budget_used = 0


def reset_process_budget() -> None:
    global _process_budget_limit, _process_budget_used
    _process_budget_limit = None
    _process_budget_used = 0


def budget_snapshot() -> Dict[str, Any]:
    limit = _budget_limit.get()
    used = _budget_used.get()
    if limit is None and _process_budget_limit is not None:
        limit = _process_budget_limit
        used = _process_budget_used
    return {
        "limit": limit,
        "used": used,
        "remaining": (limit - used) if limit is not None else None,
    }


def ensure_budget(
    *,
    stage: Optional[str],
    max_completion_tokens: int,
    prompt_chars: int = 0,
) -> None:
    """在真正发出模型请求前按保守估算拦截；未设置预算时不做限制。"""
    limit = _budget_limit.get()
    used = _budget_used.get()
    if limit is None:
        limit = _process_budget_limit
        used = _process_budget_used
    if limit is None:
        return
    # 中文/代码混合文本按约 3 字符/token 估算，宁可提前拦截。
    estimated_prompt = max(1, (max(0, prompt_chars) + 2) // 3)
    needed = estimated_prompt + max(0, int(max_completion_tokens))
    if used + needed > limit:
        raise BudgetExceededError(
            {
                "stage": stage,
                "limit": limit,
                "used": used,
                "estimated_prompt_tokens": estimated_prompt,
                "max_completion_tokens": max_completion_tokens,
                "needed": needed,
                "remaining": limit - used,
            }
        )


def _int_or_none(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _field(usage: UsageLike, name: str) -> Any:
    if isinstance(usage, dict):
        return usage.get(name)
    return getattr(usage, name, None)


def begin_stage(stage: Optional[str] = None) -> contextvars.Token:
    """开始统计一个阶段，返回用于结束统计的 token。"""
    _fallbacks.set([])
    _stage.set(stage)
    return _usage.set([])


def record_fallback(payload: Dict[str, Any]) -> None:
    """记录一次供应商降级；仅在阶段统计开启时生效。"""
    if _usage.get() is None:
        return
    _fallbacks.set([*_fallbacks.get(), payload])


def fallbacks() -> List[Dict[str, Any]]:
    return list(_fallbacks.get())


def record_usage(usage: Optional[UsageLike], *, provider: Optional[str] = None) -> None:
    """记录一次 AI 调用；usage 为 None 时字段全部记 None（模拟输出不伪造数字）。"""
    resolved_provider = provider
    if resolved_provider is None and usage is not None:
        resolved_provider = _field(usage, "provider")

    prompt_tokens = _int_or_none(_field(usage, "prompt_tokens")) if usage is not None else None
    completion_tokens = _int_or_none(_field(usage, "completion_tokens")) if usage is not None else None
    reasoning_tokens = _int_or_none(_field(usage, "reasoning_tokens")) if usage is not None else None
    entries = _usage.get()
    if entries is not None:
        entries.append(
            {
                "provider": resolved_provider,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "reasoning_tokens": reasoning_tokens,
            }
        )
    spent = (prompt_tokens or 0) + (completion_tokens or 0) + (reasoning_tokens or 0)
    if _budget_limit.get() is not None:
        _budget_used.set(_budget_used.get() + spent)
    elif _process_budget_limit is not None:
        global _process_budget_used
        _process_budget_used += spent


def _sum_field(entries: List[Dict[str, Any]], name: str) -> Optional[int]:
    values = [entry[name] for entry in entries if entry.get(name) is not None]
    return sum(values) if values else None


def finish_stage(token: contextvars.Token) -> Optional[Dict[str, Any]]:
    """结束统计并返回汇总；没有任何调用记录时返回 None。"""
    entries = _usage.get() or []
    stage = _stage.get()
    _usage.reset(token)
    _stage.set(None)
    if not entries:
        return None

    prompt_tokens = _sum_field(entries, "prompt_tokens")
    completion_tokens = _sum_field(entries, "completion_tokens")
    reasoning_tokens = _sum_field(entries, "reasoning_tokens")
    total_tokens: Optional[int] = None
    if prompt_tokens is not None or completion_tokens is not None:
        total_tokens = (prompt_tokens or 0) + (completion_tokens or 0)

    return {
        "stage": stage,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
        "calls": len(entries),
        "entries": entries,
    }
