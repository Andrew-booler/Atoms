"""AI 调用留档的纯逻辑：摘要、全文开关、保留期与采集生命周期。"""

import hashlib

import pytest

from services import ai_call_archive


def _stage(user_id: str = "u-1", build_id=None):
    return ai_call_archive.begin_stage(
        "plan", user_id=user_id, project_id=7, build_id=build_id, iteration_id=3
    )


def test_summarize_text_truncates_and_hashes_original():
    raw = "需" * 500
    result = ai_call_archive.summarize_text(raw)
    assert result["length"] == 500
    assert result["sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert result["summary"].startswith("需" * 10)
    assert len(result["summary"]) == ai_call_archive.SUMMARY_MAX_CHARS + 1  # 含省略号
    assert result["full"] is None


def test_summarize_text_redacts_secrets_and_keeps_full_when_allowed():
    raw = "Authorization: Bearer abcdefghijklmnop123 api_key=sk-live-abcdefghijklmnop"
    result = ai_call_archive.summarize_text(raw, keep_full=True)
    assert "sk-live-abcdefghijklmnop" not in result["summary"]
    assert "abcdefghijklmnop123" not in result["summary"]
    assert "sk-live-abcdefghijklmnop" not in result["full"]
    # 哈希与长度按原文计算，便于判断两次输入是否一致。
    assert result["sha256"] == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert result["length"] == len(raw)


def test_summarize_text_empty_input_has_no_fields():
    assert ai_call_archive.summarize_text(None) == {
        "summary": None,
        "sha256": None,
        "length": None,
        "full": None,
    }
    assert ai_call_archive.summarize_text("")["length"] is None


def test_full_text_is_off_by_default(monkeypatch):
    monkeypatch.delenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, raising=False)
    assert ai_call_archive.is_full_text_enabled("build-1") is False
    assert ai_call_archive.full_text_builds() == frozenset()


def test_full_text_switch_targets_single_build(monkeypatch):
    monkeypatch.setenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, "build-1, build-2")
    assert ai_call_archive.is_full_text_enabled("build-1") is True
    assert ai_call_archive.is_full_text_enabled("build-3") is False
    # 没有 build_id 时无法命中名单，保持只存摘要。
    assert ai_call_archive.is_full_text_enabled(None) is False


def test_full_text_switch_wildcard(monkeypatch):
    monkeypatch.setenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, "*")
    assert ai_call_archive.is_full_text_enabled("anything") is True


def test_retention_days_parsing(monkeypatch):
    monkeypatch.delenv(ai_call_archive.RETENTION_DAYS_FLAG, raising=False)
    assert ai_call_archive.configured_retention_days() == ai_call_archive.DEFAULT_RETENTION_DAYS

    monkeypatch.setenv(ai_call_archive.RETENTION_DAYS_FLAG, "7")
    assert ai_call_archive.configured_retention_days() == 7

    monkeypatch.setenv(ai_call_archive.RETENTION_DAYS_FLAG, "0")
    assert ai_call_archive.configured_retention_days() == 0

    monkeypatch.setenv(ai_call_archive.RETENTION_DAYS_FLAG, "not-a-number")
    assert ai_call_archive.configured_retention_days() == ai_call_archive.DEFAULT_RETENTION_DAYS


def test_record_call_outside_stage_is_noop():
    ai_call_archive.record_call(provider="mock", model="m", input_text="x")
    assert ai_call_archive.finish_stage(None) == []


def test_record_call_defaults_to_summary_only(monkeypatch):
    monkeypatch.delenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, raising=False)
    token = _stage(build_id="build-a")
    ai_call_archive.record_call(
        provider="aliyun",
        model="qwen",
        duration_ms=120,
        usage={"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
        input_text="写一个待办清单",
        output_text="<html>demo</html>",
        tool_name="read_file",
        tool_args='{"path": "app.html", "api_key": "sk-live-abcdefghijklmnop"}',
    )
    entries = ai_call_archive.finish_stage(token)

    assert len(entries) == 1
    entry = entries[0]
    assert entry["user_id"] == "u-1"
    assert entry["project_id"] == 7
    assert entry["build_id"] == "build-a"
    assert entry["iteration_id"] == 3
    assert entry["stage"] == "plan"
    assert (entry["provider"], entry["model"]) == ("aliyun", "qwen")
    assert (entry["prompt_tokens"], entry["completion_tokens"], entry["total_tokens"]) == (10, 20, 30)
    assert entry["duration_ms"] == 120
    assert entry["error_code"] is None
    assert entry["input_summary"] == "写一个待办清单"
    assert entry["input_length"] == len("写一个待办清单")
    assert entry["output_summary"] == "<html>demo</html>"
    assert entry["full_text"] is False
    assert entry["input_full"] is None and entry["output_full"] is None
    assert entry["tool_name"] == "read_file"
    assert "sk-live-abcdefghijklmnop" not in entry["tool_args_summary"]


def test_record_call_keeps_tokens_null_when_usage_missing():
    token = _stage()
    ai_call_archive.record_call(provider="mock", model="mock-fixed-v1", usage=None)
    entry = ai_call_archive.finish_stage(token)[0]
    assert entry["prompt_tokens"] is None
    assert entry["completion_tokens"] is None
    assert entry["total_tokens"] is None


def test_full_text_switch_stores_redacted_full_text(monkeypatch):
    monkeypatch.setenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, "build-full")
    token = _stage(build_id="build-full")
    ai_call_archive.record_call(
        provider="mock",
        model="m",
        input_text="需求 password=SuperSecret123",
        output_text="输出 " + "长" * 50,
    )
    entry = ai_call_archive.finish_stage(token)[0]

    assert entry["full_text"] is True
    assert "SuperSecret123" not in entry["input_full"]
    assert entry["input_full"].startswith("需求 password=[已隐藏]")
    assert entry["output_full"].startswith("输出")


def test_record_error_call_keeps_error_code(monkeypatch):
    monkeypatch.delenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, raising=False)
    token = _stage()
    ai_call_archive.record_call(
        provider="ark", model="deepseek", input_text="q", error_code="TimeoutError"
    )
    entry = ai_call_archive.finish_stage(token)[0]
    assert entry["error_code"] == "TimeoutError"
    assert entry["output_summary"] is None


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        (None, None),
        ({"provider": "aliyun"}, "aliyun"),
        (object(), None),
    ],
)
def test_provider_of_usage(usage, expected):
    assert ai_call_archive.provider_of_usage(usage) == expected
