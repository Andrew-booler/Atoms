"""生成链路的观测辅助：失败日志上下文、供应商摘要、留档落库降级。

这些是生产者代码里的纯辅助函数与失败分支，单元测试直接调用，
不依赖 PostgreSQL（DB 用 AsyncMock），保证「观测失败不影响业务」的承诺可回归。
"""

import logging
from unittest.mock import AsyncMock

import pytest

from routers import studio
from services import ai_call_archive
from services.aihub import AllProvidersFailedError, ProviderFailure


def _entries():
    token = ai_call_archive.begin_stage(
        "plan", user_id="u-1", project_id=1, build_id="b-1"
    )
    ai_call_archive.record_call(
        provider="mock", model="m", input_text="需求", output_text="输出"
    )
    return ai_call_archive.finish_stage(token)


def test_providers_summary_dedupes_and_sorts():
    exc = AllProvidersFailedError(
        [
            ProviderFailure("zhipu", "glm", "429"),
            ProviderFailure("aliyun", "qwen", "timeout"),
            ProviderFailure("zhipu", "glm", "429"),
        ]
    )
    assert studio._providers_summary(exc) == "providers=aliyun,zhipu"


def test_log_stage_failure_includes_locator_fields_and_redacts(caplog):
    caplog.set_level(logging.ERROR)
    try:
        raise RuntimeError("boom password=SuperSecret123")
    except RuntimeError as exc:
        studio._log_stage_failure(
            "plan",
            exc,
            user_id="u-9",
            project_id=3,
            build_id="b-9",
            attempt=2,
            extra="providers=aliyun",
        )

    message = next(
        record.getMessage()
        for record in caplog.records
        if "生成链路失败" in record.getMessage()
    )
    for field in ("project_id=3", "build_id=b-9", "user_id=u-9", "stage=plan", "attempt=2"):
        assert field in message
    assert "error=RuntimeError" in message
    assert "providers=aliyun" in message
    assert "SuperSecret123" not in message


async def test_persist_ai_calls_is_noop_without_ctx_or_entries():
    await studio._persist_ai_calls(None, _entries())
    await studio._persist_ai_calls(
        {"db": AsyncMock(), "user_id": "u-1", "build_id": None}, []
    )


async def test_persist_ai_calls_saves_and_commits(monkeypatch):
    save = AsyncMock(return_value=1)
    monkeypatch.setattr(studio.ai_call_archive, "save_calls", save)
    db = AsyncMock()

    await studio._persist_ai_calls(
        {"db": db, "user_id": "u-1", "build_id": "b-1"}, _entries()
    )

    save.assert_awaited_once()
    db.commit.assert_awaited_once()


async def test_persist_ai_calls_swallows_failure_and_rolls_back(monkeypatch, caplog):
    monkeypatch.setattr(studio.ai_call_archive, "save_calls", AsyncMock(return_value=1))
    db = AsyncMock()
    db.commit.side_effect = RuntimeError("db down")
    caplog.set_level(logging.WARNING)

    # 观测失败不得冒泡打断构建。
    await studio._persist_ai_calls(
        {"db": db, "user_id": "u-1", "build_id": "b-1"}, _entries()
    )

    db.rollback.assert_awaited_once()
    assert any("写入 AI 调用留档失败" in record.getMessage() for record in caplog.records)


async def test_persist_usage_swallows_failure_and_rolls_back(monkeypatch):
    monkeypatch.setattr(studio.ai_usage_store, "save_calls", AsyncMock(return_value=1))
    db = AsyncMock()
    db.commit.side_effect = RuntimeError("db down")

    await studio._persist_usage(
        {"db": db, "user_id": "u-1", "build_id": "b-1"},
        "plan",
        [{"provider": "mock", "prompt_tokens": None, "completion_tokens": None, "reasoning_tokens": None}],
    )

    db.rollback.assert_awaited_once()


@pytest.mark.parametrize("usage_ctx", [None, {}])
async def test_persist_usage_is_noop_without_ctx(usage_ctx):
    await studio._persist_usage(usage_ctx, "plan", [{"provider": "mock"}])


class _CommitFailingDb:
    """只实现 commit 且必定失败：模拟没有 rollback 能力的会话。"""

    async def commit(self):
        raise RuntimeError("db down")


async def test_persist_ai_calls_tolerates_session_without_rollback(monkeypatch):
    monkeypatch.setattr(studio.ai_call_archive, "save_calls", AsyncMock(return_value=1))
    await studio._persist_ai_calls(
        {"db": _CommitFailingDb(), "user_id": "u-1", "build_id": None}, _entries()
    )


async def test_persist_ai_calls_tolerates_rollback_failure(monkeypatch):
    monkeypatch.setattr(studio.ai_call_archive, "save_calls", AsyncMock(return_value=1))
    db = AsyncMock()
    db.commit.side_effect = RuntimeError("db down")
    db.rollback.side_effect = RuntimeError("rollback down")

    await studio._persist_ai_calls({"db": db, "user_id": "u-1", "build_id": "b-1"}, _entries())


async def test_emit_event_failure_tolerates_session_without_rollback():
    ctx = {"db": _CommitFailingDb(), "user_id": "u-1", "project_id": 1, "build_id": None}
    await studio._emit_event(ctx, "error", stage="plan", message="写入失败")


async def test_emit_event_failure_tolerates_rollback_failure():
    db = AsyncMock()
    db.commit.side_effect = RuntimeError("db down")
    db.rollback.side_effect = RuntimeError("rollback down")
    ctx = {"db": db, "user_id": "u-1", "project_id": 1, "build_id": None}

    await studio._emit_event(ctx, "error", stage="plan", message="写入失败")
