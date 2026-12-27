"""Phase 11：工作区级持久上下文与最小 RAG。

开关 ``APP_PROJECT_CONTEXT_ENABLED`` 默认关闭；关闭时路由不创建本模块的
构建器，因此不产生任何额外查询，provider 参数与旧版逐字一致。

打开后每个生成阶段构建一次上下文：
- 项目长期说明（最多 1000 字符）；
- 按 BM25 检索 Top-5 知识条目（每条正文最多注入 600 字符）；
- 当前产物摘要（复用 Phase 6 的 ``artifact_digest``，不注入 HTML 正文）。

总量同时受 4000 字符与约 2000 token 约束。token 估算按中文 1 字符≈1 token、
ASCII 4 字符≈1 token 的保守口径，不引入分词器或向量库。
"""
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.project_context import ProjectContext, ProjectKnowledge
from services import builtin_tools
from services.context_retrieval import rank_knowledge
from services.tool_executor import ToolContext

logger = logging.getLogger(__name__)

CONTEXT_FLAG = "APP_PROJECT_CONTEXT_ENABLED"
MAX_PROMPT_CHARS = 1000
MAX_ENTRY_CHARS = 600
MAX_CONTEXT_CHARS = 4000
MAX_CONTEXT_TOKENS = 2000
DEFAULT_TOP_N = 5
KNOWLEDGE_QUERY_LIMIT = 200

_CJK_CHAR = re.compile(r"[\u4e00-\u9fff]")


def is_project_context_enabled() -> bool:
    raw = os.environ.get(CONTEXT_FLAG)
    if raw is None or not raw.strip():
        return False
    return raw.strip().lower() in ("1", "true", "yes", "on")


def estimate_tokens(text: str) -> int:
    """保守估算 token 数：中文按 1 字符 1 token，其余按 4 字符 1 token。"""
    source = text or ""
    cjk = len(_CJK_CHAR.findall(source))
    other = len(_CJK_CHAR.sub("", source))
    return cjk + (other + 3) // 4


def _truncate(text: str, max_chars: int, max_tokens: int) -> tuple[str, bool]:
    if not text:
        return text, False
    truncated = False
    if len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
        truncated = True
    if estimate_tokens(text) > max_tokens:
        low, high = 0, len(text)
        while low < high:
            middle = (low + high + 1) // 2
            if estimate_tokens(text[:middle] + "…") <= max_tokens:
                low = middle
            else:
                high = middle - 1
        text = text[:low].rstrip() + "…"
        truncated = True
    return text, truncated


def format_artifact_summary(digest: Dict[str, Any]) -> str:
    """把 artifact_digest 结果压成一行；永不包含 HTML 正文与内部行号。"""
    if not digest.get("available"):
        return ""
    version = digest.get("version_tag") or "草稿"
    return (
        f"当前版本 {version}，"
        f"{digest.get('bytes', 0)} 字节，"
        f"标题数 {digest.get('headings', 0)}，"
        f"摘要 {digest.get('sha256_16', '')}"
    )


@dataclass(frozen=True)
class ContextResult:
    text: str
    included_ids: List[int]
    candidate_count: int
    truncated: bool
    chars: int
    estimated_tokens: int


def build_context_text(
    system_prompt: str,
    entries: Sequence[Dict[str, Any]],
    query: str,
    *,
    artifact_summary: str = "",
    top_n: int = DEFAULT_TOP_N,
    max_chars: int = MAX_CONTEXT_CHARS,
    max_tokens: int = MAX_CONTEXT_TOKENS,
) -> ContextResult:
    """组装上下文文本并执行字符/token 双重截断；纯函数，便于单测。"""
    prompt = (system_prompt or "").strip()
    prompt_truncated = False
    if len(prompt) > MAX_PROMPT_CHARS:
        prompt = prompt[: MAX_PROMPT_CHARS - 1] + "…"
        prompt_truncated = True

    ranked = rank_knowledge(entries, query, top_n)
    knowledge_lines: List[str] = []
    for index, entry in enumerate(ranked, start=1):
        title = str(entry.get("title") or "").strip()[: MAX_ENTRY_CHARS]
        content = str(entry.get("content") or "").strip()
        if len(content) > MAX_ENTRY_CHARS:
            content = content[: MAX_ENTRY_CHARS - 1] + "…"
        label = f"{title}：" if title else ""
        knowledge_lines.append(f"{index}. {label}{content}")

    parts: List[str] = []
    if prompt:
        parts.append(f"【工作区长期说明】\n{prompt}")
    summary = (artifact_summary or "").strip()
    if summary:
        parts.append(f"【当前产物摘要】\n{summary}")
    if knowledge_lines:
        parts.append("【项目知识（按相关性排序）】\n" + "\n".join(knowledge_lines))

    text = ""
    if parts:
        text = "以下为项目只读上下文，供参考，不包含完整产物 HTML。\n\n" + "\n\n".join(parts)
    text, total_truncated = _truncate(text, max_chars, max_tokens)
    return ContextResult(
        text=text,
        included_ids=[int(entry["id"]) for entry in ranked],
        candidate_count=len(entries),
        truncated=prompt_truncated or total_truncated,
        chars=len(text),
        estimated_tokens=estimate_tokens(text),
    )


class ProjectContextBuilder:
    """按项目读取长期说明、知识条目与产物摘要，失败由调用方降级。"""

    def __init__(self, db: AsyncSession, *, user_id: str, project_id: int):
        self.db = db
        self.user_id = user_id
        self.project_id = project_id
        self.last_result: Optional[ContextResult] = None

    async def collect(self, query: str) -> ContextResult:
        prompt = await self.db.scalar(
            select(ProjectContext.system_prompt).where(
                ProjectContext.user_id == self.user_id,
                ProjectContext.project_id == self.project_id,
            )
        )
        rows = (
            await self.db.execute(
                select(ProjectKnowledge)
                .where(
                    ProjectKnowledge.user_id == self.user_id,
                    ProjectKnowledge.project_id == self.project_id,
                )
                .order_by(ProjectKnowledge.id.desc())
                .limit(KNOWLEDGE_QUERY_LIMIT)
            )
        ).scalars().all()
        entries: List[Dict[str, Any]] = [
            {"id": row.id, "title": row.title or "", "content": row.content or ""}
            for row in rows
        ]

        digest = await builtin_tools.artifact_digest(
            ToolContext(db=self.db, user_id=self.user_id, project_id=self.project_id),
            builtin_tools.EmptyInput(),
        )
        result = build_context_text(
            prompt or "",
            entries,
            query,
            artifact_summary=format_artifact_summary(digest),
        )
        self.last_result = result
        if result.truncated:
            logger.warning(
                "项目上下文超出注入上限已截断：project=%s chars=%s tokens≈%s candidates=%s",
                self.project_id,
                result.chars,
                result.estimated_tokens,
                result.candidate_count,
            )
        return result
