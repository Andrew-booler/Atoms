"""AI 调用留档：真实 PostgreSQL 落库、全文开关与保留期清理。

AI 边界全部走测试宿主的 mock provider（不调真实模型）；断言只依赖本仓库代码。
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from models.ai_call_records import AiCallRecord
from services import ai_call_archive, studio_output
from testing import studio_app as host

API = "/api/v1/studio"


async def _rows(*where):
    async with host.sessions() as session:
        result = await session.execute(select(AiCallRecord).where(*where))
        return list(result.scalars().all())


async def _save(entries):
    async with host.sessions() as session:
        saved = await ai_call_archive.save_calls(session, entries)
        await session.commit()
        return saved


async def _stage_entries(build_id, *, input_text, output_text):
    token = ai_call_archive.begin_stage(
        "plan", user_id=host.TEST_USER_ID, project_id=1, build_id=build_id, iteration_id=5
    )
    ai_call_archive.record_call(
        provider="mock",
        model="mock-fixed-v1",
        duration_ms=7,
        input_text=input_text,
        output_text=output_text,
    )
    return ai_call_archive.finish_stage(token)


async def test_plan_call_is_archived_from_mock_provider(client, monkeypatch):
    """端到端：mock 生成链路必须留档，且默认不落全文。"""
    monkeypatch.delenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, raising=False)
    project = (
        await client.post(f"{API}/projects", json={"name": "留档", "description": ""})
    ).json()
    requirement = "做一个待办清单，支持新增与勾选"
    await client.post(
        f"{API}/projects/{project['id']}/messages",
        json={"role": "user", "kind": "requirement", "content": requirement},
    )

    response = await client.post(
        f"{API}/projects/{project['id']}/plan",
        json={"requirement": requirement, "profile": None},
    )
    assert response.status_code == 200

    rows = await _rows(
        AiCallRecord.user_id == host.TEST_USER_ID, AiCallRecord.stage == "plan"
    )
    assert rows, "生成阶段的模型调用必须留档"
    row = rows[-1]
    assert row.provider == "mock"
    assert row.model == studio_output.MockOutputProvider.MOCK_MODEL
    assert row.project_id == project["id"]
    assert row.error_code is None
    assert row.input_summary
    assert requirement in row.input_summary
    assert row.input_length is not None and row.input_sha256
    assert row.output_summary is not None
    # 默认只存摘要：全文列必须为空。
    assert row.full_text is False
    assert row.input_full is None and row.output_full is None


async def test_default_keeps_summary_only_and_redacted(client, monkeypatch):
    monkeypatch.delenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, raising=False)
    entries = await _stage_entries(
        "build-summary-only",
        input_text="输入 api_key=sk-live-abcdefghijklmnop",
        output_text="输出正文",
    )
    assert await _save(entries) == 1

    rows = await _rows(AiCallRecord.build_id == "build-summary-only")
    assert len(rows) == 1
    row = rows[0]
    assert row.full_text is False
    assert row.input_full is None and row.output_full is None
    assert row.input_summary.startswith("输入 api_key=[已隐藏]")
    assert "sk-live-abcdefghijklmnop" not in row.input_summary


async def test_full_text_switch_stores_redacted_full_text(client, monkeypatch):
    monkeypatch.setenv(ai_call_archive.FULL_TEXT_BUILDS_FLAG, "build-full-text")
    entries = await _stage_entries(
        "build-full-text",
        input_text="需求 password=SuperSecret123",
        output_text="输出正文",
    )
    assert await _save(entries) == 1

    rows = await _rows(AiCallRecord.build_id == "build-full-text")
    assert len(rows) == 1
    row = rows[0]
    assert row.full_text is True
    assert "SuperSecret123" not in (row.input_full or "")
    assert row.input_full.startswith("需求 password=[已隐藏]")
    assert row.output_full == "输出正文"


async def test_cleanup_expired_removes_rows_past_retention(client, monkeypatch):
    monkeypatch.delenv(ai_call_archive.RETENTION_DAYS_FLAG, raising=False)
    now = datetime.now(timezone.utc)
    async with host.sessions() as session:
        session.add_all(
            [
                AiCallRecord(
                    user_id="archive-clean-user",
                    build_id="old-build",
                    input_summary="旧",
                    full_text=False,
                    created_at=now - timedelta(days=40),
                ),
                AiCallRecord(
                    user_id="archive-clean-user",
                    build_id="new-build",
                    input_summary="新",
                    full_text=False,
                    created_at=now - timedelta(days=1),
                ),
            ]
        )
        await session.commit()

    async with host.sessions() as session:
        removed = await ai_call_archive.cleanup_expired(session, now=now)
        await session.commit()

    assert removed == 1
    rows = await _rows(AiCallRecord.user_id == "archive-clean-user")
    assert [row.build_id for row in rows] == ["new-build"]


async def test_cleanup_skips_when_retention_not_positive(client):
    async with host.sessions() as session:
        session.add(
            AiCallRecord(
                user_id="archive-keep-user",
                build_id="keep-build",
                input_summary="保留",
                full_text=False,
                created_at=datetime.now(timezone.utc) - timedelta(days=365),
            )
        )
        await session.commit()

    async with host.sessions() as session:
        assert await ai_call_archive.cleanup_expired(session, retention_days=0) == 0
        await session.commit()

    rows = await _rows(AiCallRecord.user_id == "archive-keep-user")
    assert len(rows) == 1
