"""Phase 11：上下文组装、截断与开关的纯函数测试（无数据库）。"""
import pytest

from services import project_context as ctx


def test_flag_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv(ctx.CONTEXT_FLAG, raising=False)
    assert ctx.is_project_context_enabled() is False


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_flag_accepts_standard_truthy_values(monkeypatch, value):
    monkeypatch.setenv(ctx.CONTEXT_FLAG, value)
    assert ctx.is_project_context_enabled() is True


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "", "  "])
def test_flag_rejects_falsy_values(monkeypatch, value):
    monkeypatch.setenv(ctx.CONTEXT_FLAG, value)
    assert ctx.is_project_context_enabled() is False


def test_estimate_tokens_is_conservative_for_cjk_and_ascii():
    assert ctx.estimate_tokens("") == 0
    assert ctx.estimate_tokens("中") == 1
    assert ctx.estimate_tokens("abcd") == 1
    assert ctx.estimate_tokens("abcde") == 2


def test_artifact_summary_never_contains_html():
    assert ctx.format_artifact_summary({"available": False}) == ""

    summary = ctx.format_artifact_summary(
        {
            "available": True,
            "version_tag": "v3",
            "bytes": 4096,
            "headings": 7,
            "sha256_16": "abcdef0123456789",
        }
    )
    assert summary == "当前版本 v3，4096 字节，标题数 7，摘要 abcdef0123456789"
    assert "<html" not in summary


def test_build_context_is_empty_without_any_source():
    result = ctx.build_context_text("", [], "")

    assert result.text == ""
    assert result.included_ids == []
    assert result.candidate_count == 0
    assert result.truncated is False


def test_build_context_assembles_all_three_blocks():
    result = ctx.build_context_text(
        "使用蓝色主色",
        [
            {"id": 1, "title": "配色", "content": "主色 #2563eb"},
            {"id": 2, "title": "交互", "content": "勾选后置灰"},
        ],
        "配色",
        artifact_summary="当前版本 v1，1024 字节，标题数 2，摘要 deadbeef",
    )

    assert "【工作区长期说明】" in result.text
    assert "【当前产物摘要】" in result.text
    assert "【项目知识（按相关性排序）】" in result.text
    assert "1. 配色：主色 #2563eb" in result.text
    assert result.included_ids == [1]
    assert result.candidate_count == 2


def test_build_context_truncates_prompt_at_char_limit():
    result = ctx.build_context_text("长" * 1500, [], "")

    assert result.truncated is True
    assert result.text.count("长") <= ctx.MAX_PROMPT_CHARS


def test_build_context_caps_each_entry_content():
    result = ctx.build_context_text(
        "",
        [{"id": 9, "title": "长文", "content": "知" * 900}],
        "知识",
        max_chars=10_000,
        max_tokens=10_000,
    )

    assert ("知" * (ctx.MAX_ENTRY_CHARS - 1)) + "…" in result.text
    assert "知" * ctx.MAX_ENTRY_CHARS not in result.text


def test_build_context_enforces_total_char_limit():
    result = ctx.build_context_text(
        "说" * 1000,
        [{"id": 1, "title": "知识", "content": "识" * 600}] * 3,
        "知识",
        max_chars=1200,
    )

    assert len(result.text) <= 1200
    assert result.truncated is True


def test_build_context_enforces_total_token_limit():
    entries = [{"id": index, "title": "知识", "content": "识" * 600} for index in range(1, 6)]
    result = ctx.build_context_text("说" * 1000, entries, "知识")

    assert result.truncated is True
    assert result.estimated_tokens <= ctx.MAX_CONTEXT_TOKENS
    assert result.text.endswith("…")


def test_build_context_keeps_top_n_entries_only():
    entries = [{"id": index, "title": f"待办{index}", "content": "待办"} for index in range(1, 9)]
    result = ctx.build_context_text("", entries, "待办", top_n=3)

    assert len(result.included_ids) == 3
    assert result.candidate_count == 8


def test_cost_limits_are_declared():
    assert ctx.MAX_PROMPT_CHARS == 1000
    assert ctx.MAX_ENTRY_CHARS == 600
    assert ctx.MAX_CONTEXT_CHARS == 4000
    assert ctx.MAX_CONTEXT_TOKENS == 2000
    assert ctx.DEFAULT_TOP_N == 5
    assert ctx.KNOWLEDGE_QUERY_LIMIT == 200
