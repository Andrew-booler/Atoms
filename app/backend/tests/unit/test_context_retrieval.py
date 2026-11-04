"""Phase 11：确定性检索纯函数测试（无数据库、无外部依赖）。"""
from services.context_retrieval import BM25_B, BM25_K1, rank_knowledge, tokenize


def test_tokenize_splits_ascii_and_chinese_pairs():
    tokens = tokenize("Todo List 待办清单")
    assert tokens[:2] == ["todo", "list"]
    # 中文单字与相邻双字都参与召回。
    assert {"待", "办", "清", "单", "待办", "办清", "清单"}.issubset(set(tokens))


def test_tokenize_drops_stopwords_and_single_chars():
    tokens = tokenize("the a 的 了 x")
    assert tokens == []


def test_tokenize_is_stable_for_empty_input():
    assert tokenize("") == []


def test_rank_returns_empty_without_query_tokens():
    entries = [{"id": 1, "title": "待办", "content": "清单"}]
    assert rank_knowledge(entries, "的") == []
    assert rank_knowledge([], "待办") == []


def test_rank_prefers_title_match_and_is_deterministic():
    entries = [
        {"id": 1, "title": "配色规范", "content": "todo 列表使用蓝色主色"},
        {"id": 2, "title": "Todo 交互", "content": "勾选后置灰"},
        {"id": 3, "title": "无关", "content": "字体大小"},
    ]
    ranked = rank_knowledge(entries, "todo", top_n=2)

    assert [item["id"] for item in ranked] == [2, 1]
    assert ranked[0]["score"] > ranked[1]["score"] > 0


def test_rank_keeps_input_order_when_scores_tie():
    entries = [
        {"id": 1, "title": "", "content": "待办清单"},
        {"id": 2, "title": "", "content": "待办清单"},
    ]
    ranked = rank_knowledge(entries, "待办")

    assert [item["id"] for item in ranked] == [1, 2]
    assert ranked[0]["score"] == ranked[1]["score"]


def test_rank_skips_entries_without_any_match():
    entries = [
        {"id": 1, "title": "", "content": "配色规范"},
        {"id": 2, "title": "", "content": "待办清单"},
    ]
    ranked = rank_knowledge(entries, "待办")

    assert [item["id"] for item in ranked] == [2]


def test_rank_respects_top_n_and_does_not_mutate_input():
    entries = [
        {"id": 1, "title": "a", "content": "todo"},
        {"id": 2, "title": "b", "content": "todo"},
        {"id": 3, "title": "c", "content": "todo"},
    ]
    snapshot = [dict(entry) for entry in entries]

    ranked = rank_knowledge(entries, "todo", top_n=2)

    assert len(ranked) == 2
    assert entries == snapshot
    assert "score" not in entries[0]


def test_rank_uses_standard_bm25_constants():
    assert (BM25_K1, BM25_B) == (1.2, 0.75)
