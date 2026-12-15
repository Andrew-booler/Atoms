"""Phase 5：checkpoint 开关、恢复选择与零写入保护（纯函数/轻量替身）。"""
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from models.studio_iteration_steps import (
    STATUS_COMPLETED,
    STATUS_FAILED,
    STATUS_RUNNING,
    StudioIterationStep,
)
from services import agent_orchestrator, studio_checkpoints


def _step(stage: str, status: str):
    return SimpleNamespace(stage=stage, status=status)


def test_flag_defaults_off_and_reads_env(monkeypatch):
    monkeypatch.delenv(studio_checkpoints.CHECKPOINT_FLAG, raising=False)
    assert studio_checkpoints.is_checkpoint_enabled() is False

    monkeypatch.setenv(studio_checkpoints.CHECKPOINT_FLAG, "on")
    assert studio_checkpoints.is_checkpoint_enabled() is True

    monkeypatch.setenv(studio_checkpoints.CHECKPOINT_FLAG, "")
    assert studio_checkpoints.is_checkpoint_enabled() is False


@pytest.mark.parametrize(
    ("steps", "has_plan", "has_outline", "has_version", "expected"),
    [
        ([], False, False, False, "plan"),
        ([_step("plan", "completed")], True, False, False, "outline"),
        (
            [_step("plan", "completed"), _step("outline", "completed")],
            True,
            True,
            False,
            "artifact",
        ),
        (
            [
                _step("plan", "completed"),
                _step("outline", "completed"),
                _step("artifact", "completed"),
            ],
            True,
            True,
            True,
            None,
        ),
        # 步骤已完成但恢复数据缺失时必须重做，而不是误判为已完成。
        ([_step("plan", "completed")], False, False, False, "plan"),
    ],
)
def test_resume_stage_follows_pipeline_and_readiness(
    steps, has_plan, has_outline, has_version, expected
):
    assert (
        studio_checkpoints.resume_stage(
            steps,
            has_plan=has_plan,
            has_outline=has_outline,
            has_version=has_version,
        )
        == expected
    )


def test_resume_stage_ignores_running_and_failed_steps():
    steps = [
        _step("plan", "completed"),
        _step("outline", "failed"),
        _step("artifact", "running"),
    ]
    assert (
        studio_checkpoints.resume_stage(
            steps, has_plan=True, has_outline=True, has_version=True
        )
        == "outline"
    )


async def test_store_without_iteration_is_noop():
    """未绑定 iteration 时所有写操作直接返回，不触碰数据库。"""
    store = studio_checkpoints.DbCheckpointStore(
        None, user_id="u", project_id=1, iteration_id=None
    )
    assert store.active is False
    assert await store.steps() == []
    assert await store.latest("plan") is None
    await store.begin("plan")
    await store.succeed("plan", {"x": 1})
    await store.fail("plan", error_code="X")
    await store.attach_version(1)
    await store.clear()


async def test_orchestrator_drops_checkpoints_when_flag_off(monkeypatch):
    class _Store:
        def __init__(self):
            self.calls = []

        async def begin(self, stage, payload=None):
            self.calls.append(("begin", stage))

        async def succeed(self, stage, payload=None):
            self.calls.append(("succeed", stage))

        async def fail(self, stage, **kwargs):
            self.calls.append(("fail", stage))

    class _Provider:
        async def plan(self, requirement, **kwargs):
            return {"summary": "计划", "steps": []}

    monkeypatch.delenv(studio_checkpoints.CHECKPOINT_FLAG, raising=False)
    store = _Store()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _Provider(), enabled=False, checkpoints=store
    )
    assert orchestrator.checkpoints is None
    await orchestrator.plan("需求")
    assert store.calls == []

    monkeypatch.setenv(studio_checkpoints.CHECKPOINT_FLAG, "true")
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _Provider(), enabled=False, checkpoints=store
    )
    await orchestrator.plan("需求")
    assert store.calls == [("begin", "plan"), ("succeed", "plan")]


async def _sqlite_session():
    """内存 SQLite 覆盖 DbCheckpointStore 的真实读写与隔离语义。"""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(StudioIterationStep.__table__.create)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def test_store_transitions_and_retry_attempt():
    engine, sessions = await _sqlite_session()
    try:
        async with sessions() as db:
            store = studio_checkpoints.DbCheckpointStore(
                db, user_id="u1", project_id=7, iteration_id=3
            )
            await store.begin("plan")
            row = await store.latest("plan")
            assert (row.status, row.attempt) == (STATUS_RUNNING, 1)

            await store.succeed("plan", {"steps": 2})
            row = await store.latest("plan")
            assert row.status == STATUS_COMPLETED
            assert store.payload_of(row) == {"steps": 2}

            await store.begin("plan")
            retry = await store.latest("plan")
            assert (retry.status, retry.attempt) == (STATUS_RUNNING, 2)

            await store.fail("plan", error_code="STUDIO_PLAN_FAILED")
            failed = await store.latest("plan")
            assert failed.status == STATUS_FAILED
            assert failed.error_code == "STUDIO_PLAN_FAILED"

            rows = await store.steps()
            assert [(item.attempt, item.status) for item in rows] == [
                (1, STATUS_COMPLETED),
                (2, STATUS_FAILED),
            ]
    finally:
        await engine.dispose()


async def test_store_attach_version_and_tenant_isolation():
    engine, sessions = await _sqlite_session()
    try:
        async with sessions() as db:
            store = studio_checkpoints.DbCheckpointStore(
                db, user_id="u1", project_id=7, iteration_id=3
            )
            await store.begin("artifact")
            await store.succeed("artifact", {"bytes": 100})
            await store.attach_version(42)
            row = await store.latest("artifact")
            assert store.payload_of(row) == {"bytes": 100, "version_id": 42}

            other = studio_checkpoints.DbCheckpointStore(
                db, user_id="u2", project_id=7, iteration_id=3
            )
            assert await other.steps() == []
            assert await other.latest("artifact") is None
            await other.begin("plan")
            assert len(await other.steps()) == 1
            assert len(await store.steps()) == 1

            await store.clear()
            assert await store.steps() == []
    finally:
        await engine.dispose()
