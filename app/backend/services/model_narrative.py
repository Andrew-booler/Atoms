"""模型自然语言说明（思考/设计说明）的采集与清洗。

为什么单独一层：provider 会同时返回思考正文与代码/JSON，而对话区只允许出现
自然语言。本模块做两件事，且都不改变既有生成链路：

1. 采集：用 ContextVar 在单次阶段内记录 provider 返回的思考正文，形状与
   ``services.ai_usage`` 一致，不修改 OutputProvider 的接口。
2. 清洗：去掉代码块、整页 HTML、JSON 外层结构与疑似密钥/绝对路径，只保留
   自然语言；超长按字符上限截断并标记，交由前端折叠展示。

没有思考正文时不伪造：调用方退回结构化字段（如 Outline 的 features）展示。
"""

import contextvars
import re
from typing import Any, Dict, List, Optional

from schemas.aihub import GenTxtResponse

#: 单条说明的最大字符数；超出按行/空格边界截断并标记 truncated。
MAX_NARRATIVE_CHARS = 600
#: 单次阶段最多保留的说明条数（多次重试只保留最近几条，避免堆叠刷屏）。
MAX_NARRATIVE_ENTRIES = 2

#: 字段名来源：provider 思考正文 / 结构化字段。
SOURCE_REASONING = "reasoning"
SOURCE_OUTLINE = "outline"

_entries: contextvars.ContextVar[Optional[List[str]]] = contextvars.ContextVar(
    "studio_model_narrative_entries", default=None
)
_scope_stage: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "studio_model_narrative_stage", default=None
)

#: 围栏代码块：```lang ... ```；未闭合时裁到文本末尾，避免残留半段代码。
_FENCE_RE = re.compile(r"```[^\n]*\n?[\s\S]*?(?:```|$)")
#: 整页 HTML 文档：从 doctype/html 开始到 </html>（缺失结束标签时裁到末尾）。
_HTML_DOC_RE = re.compile(
    r"(?:<!doctype[^>]*>\s*)?<html\b[\s\S]*?(?:</html\s*>|$)", re.IGNORECASE
)
#: 内联脚本/样式块。
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[\s\S]*?</\1\s*>", re.IGNORECASE)
#: 单行代码/标记/JSON 片段；匹配整行即整行丢弃。
_CODE_LINE_RES = (
    re.compile(r"^\s*</?[a-zA-Z][a-zA-Z0-9-]*(\s[^>]*)?>.*$"),
    re.compile(r"^\s*[\[\]{}]\s*[,;]?\s*$"),
    re.compile(r'^\s*"[^"]{1,60}"\s*:\s*\S.*$'),
    re.compile(r"^\s*(function|const|let|var|class|import|export|def|async)\s+\S.*$"),
    re.compile(r"^\s*(@media|@import|\.[\w-]+\s*\{|#[\w-]+\s*\{).*$"),
)
#: 敏感信息：密钥、令牌、绝对路径。命中即替换，不落库、不回传。
_SECRET_RES = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "[已隐藏]"),
    (re.compile(r"\bBearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer [已隐藏]"),
    (
        re.compile(r"(?i)\b(api[_-]?key|secret|token|password)\b\s*[:=]\s*\S+"),
        r"\1=[已隐藏]",
    ),
    (re.compile(r"[A-Za-z]:\\[^\s\"'<>，。；;、]+"), "[路径已省略]"),
    (
        re.compile(r"(?<![\w/])/(?:home|Users|root|var|etc|opt)/[^\s\"'<>，。；;、]+"),
        "[路径已省略]",
    ),
)


def _strip_blocks(text: str) -> tuple[str, bool]:
    """去掉围栏代码、整页 HTML、脚本/样式块；返回 (文本, 是否含代码)。"""
    cleaned = text
    for pattern in (_FENCE_RE, _HTML_DOC_RE, _SCRIPT_STYLE_RE):
        updated = pattern.sub("\n", cleaned)
        if updated != cleaned:
            cleaned = updated
    return cleaned, cleaned != text


def _drop_code_lines(text: str) -> tuple[str, bool]:
    """按行丢弃代码/标记/JSON 片段；返回 (文本, 是否丢弃过)。"""
    kept: List[str] = []
    dropped = False
    for line in text.split("\n"):
        if any(pattern.match(line) for pattern in _CODE_LINE_RES):
            dropped = True
            continue
        kept.append(line)
    return "\n".join(kept), dropped


def _redact(text: str) -> str:
    cleaned = text
    for pattern, replacement in _SECRET_RES:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def _normalize(text: str) -> str:
    """收敛空白：去行尾空格、合并连续空行、去首尾空行。"""
    lines = [line.rstrip() for line in text.split("\n")]
    collapsed: List[str] = []
    for line in lines:
        if not line.strip() and (not collapsed or not collapsed[-1].strip()):
            continue
        collapsed.append(line)
    return "\n".join(collapsed).strip()


def _truncate(text: str, limit: int = MAX_NARRATIVE_CHARS) -> tuple[str, bool]:
    """按字符上限截断，优先在换行或空格处断开，避免截断到半个词。"""
    if len(text) <= limit:
        return text, False
    window = text[:limit]
    cut = max(window.rfind("\n"), window.rfind(" "))
    if cut < limit // 2:
        cut = limit
    return window[:cut].rstrip() + "…", True


def sanitize(text: Optional[str]) -> Dict[str, Any]:
    """把模型原文清洗成可展示的自然语言。

    返回 ``{text, had_code, truncated}``：``text`` 为空表示只剩代码/结构，
    调用方应改为占位摘要；``had_code`` 表示原文含代码，供前端决定是否提示。
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return {"text": "", "had_code": False, "truncated": False}

    stripped, had_code = _strip_blocks(raw)
    kept, dropped_lines = _drop_code_lines(stripped)
    cleaned = _normalize(_redact(kept))
    cleaned, truncated = _truncate(cleaned)
    return {
        "text": cleaned,
        "had_code": had_code or dropped_lines,
        "truncated": truncated,
    }


def payload(text: Optional[str], *, source: str = SOURCE_REASONING) -> Optional[Dict[str, Any]]:
    """构造写进消息 meta 的说明对象；清洗后为空时返回 None（不写空壳）。"""
    cleaned = sanitize(text)
    if not cleaned["text"]:
        return None
    return {
        "source": source,
        "text": cleaned["text"],
        "truncated": cleaned["truncated"],
    }


def begin_stage(stage: Optional[str]) -> contextvars.Token:
    """开始采集一个阶段的说明；返回用于结束采集的 token。"""
    _scope_stage.set((stage or "").strip() or None)
    return _entries.set([])


def record(response_or_text: Any, *, stage: Optional[str] = None) -> None:
    """记录一次模型调用的思考正文；未开启采集、阶段不匹配或清洗后为空时忽略。

    传入 ``GenTxtResponse`` 时自动取 ``reasoning``；也接受纯文本，便于测试。
    """
    entries = _entries.get()
    if entries is None:
        return
    scope = _scope_stage.get()
    if stage and scope and stage != scope:
        return
    text = (
        getattr(response_or_text, "reasoning", None)
        if isinstance(response_or_text, GenTxtResponse)
        else response_or_text
    )
    if not isinstance(text, str):
        return
    cleaned = sanitize(text)["text"]
    if not cleaned:
        return
    if cleaned in entries:
        return
    entries.append(cleaned)
    # 只保留最近几条：重试/修复调用的旧说明不重复堆叠。
    del entries[:-MAX_NARRATIVE_ENTRIES]


def peek() -> Optional[Dict[str, Any]]:
    """读取当前阶段已采集的说明（不结束采集）；没有可用内容时返回 None。"""
    entries = _entries.get() or []
    if not entries:
        return None
    return payload("\n\n".join(entries))


def finish_stage(token: contextvars.Token) -> Optional[Dict[str, Any]]:
    """结束采集并返回说明；无思考正文时返回 None（调用方退回结构化字段）。"""
    result = peek()
    _entries.reset(token)
    _scope_stage.set(None)
    return result


def from_outline(outline: Optional[Dict[str, Any]], *, limit: int = 4) -> Optional[Dict[str, Any]]:
    """用 Outline 里模型自己写的功能描述作为「模型说明」，不伪造思考过程。"""
    features = [
        str(item).strip()
        for item in (outline or {}).get("features") or []
        if str(item).strip()
    ]
    if not features:
        return None
    return payload("本次实现：" + "；".join(features[:limit]) + "。", source=SOURCE_OUTLINE)
