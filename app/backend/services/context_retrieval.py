"""Phase 11：确定性知识检索（BM25 风格，无向量库、无外部依赖）。

分词规则：
- ASCII 字母/数字按连续词切分，长度 >= 2 且不在停用词表；
- 中文按连续片段切分，同时产出单字与相邻双字，兼顾召回与短语匹配；
- 标题参与两次、正文参与一次，作为轻量标题加权。

打分使用标准 BM25（k1=1.2、b=0.75），IDF 由当前候选集计算；同分按输入
顺序稳定排序，因此结果完全可测，不依赖随机数、数据库排序或外部服务。
"""
import math
import re
from collections import Counter
from typing import Any, Dict, List, Sequence

_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_ASCII_WORD = re.compile(r"[a-z0-9]+")

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is",
    "it", "of", "on", "or", "that", "the", "this", "to", "with",
    "的", "了", "是", "在", "和", "与", "及", "或", "请", "你", "我", "他",
    "她", "它", "们", "这", "那", "个", "要", "做", "用", "把", "被", "给",
    "对", "上", "下", "中", "有", "无", "不", "就", "都", "而", "也", "还",
    "为", "以", "并", "等", "可", "能", "会", "将", "让", "从", "到", "向",
}

BM25_K1 = 1.2
BM25_B = 0.75
_TITLE_WEIGHT = 2


def tokenize(text: str) -> List[str]:
    """把中英混合文本切成稳定 token；纯函数，不做任何 I/O。"""
    lowered = (text or "").lower()
    tokens: List[str] = []
    for word in _ASCII_WORD.findall(lowered):
        if len(word) >= 2 and word not in _STOPWORDS:
            tokens.append(word)
    for run in _CJK_RUN.findall(lowered):
        tokens.extend(char for char in run if char not in _STOPWORDS)
        tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
    return tokens


def rank_knowledge(
    entries: Sequence[Dict[str, Any]], query: str, top_n: int = 5
) -> List[Dict[str, Any]]:
    """按 BM25 返回 Top-N 条目；每条附加 ``score``，不改写入参。"""
    if not entries or top_n <= 0:
        return []
    query_tokens = tokenize(query)
    if not query_tokens:
        return []

    documents: List[List[str]] = []
    for entry in entries:
        title = str(entry.get("title") or "")
        content = str(entry.get("content") or "")
        documents.append(tokenize(title) * _TITLE_WEIGHT + tokenize(content))

    total = len(documents)
    average_length = sum(len(document) for document in documents) / total or 1.0
    document_frequencies: Counter[str] = Counter()
    for document in documents:
        document_frequencies.update(set(document))

    idf = {
        term: math.log(1.0 + (total - document_frequencies[term] + 0.5) / (document_frequencies[term] + 0.5))
        for term in set(query_tokens)
    }

    scored: List[tuple[float, int, Dict[str, Any]]] = []
    for index, (entry, document) in enumerate(zip(entries, documents)):
        frequencies = Counter(document)
        score = 0.0
        for term in query_tokens:
            frequency = frequencies.get(term, 0)
            if not frequency:
                continue
            denominator = frequency + BM25_K1 * (
                1.0 - BM25_B + BM25_B * len(document) / average_length
            )
            score += idf[term] * frequency * (BM25_K1 + 1.0) / denominator
        if score > 0:
            scored.append((score, index, entry))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        {**entry, "score": round(score, 6)}
        for score, _, entry in scored[:top_n]
    ]
