"""Phase 6 修复：同 run 并发写入交接记录时 seq 不撞唯一约束。

每个协程使用独立会话，模拟两个请求同时写入同一 run；seq 正确性由数据库
``uq_agent_handoffs_run_seq`` 与 ON CONFLICT 重试保证，不依赖调用方串行。
"""
import asyncio
import uuid

from sqlalchemy import select

from services import agent_handoffs
from testing import studio_app as host


async def test_concurrent_records_same_run_have_unique_seq():
    run_id = f"concurrent-{uuid.uuid4().hex[:10]}"

    async def write(stage: str) -> None:
        async with host.sessions() as session:
            recorder = agent_handoffs.HandoffRecorder(
                session,
                user_id=host.TEST_USER_ID,
                project_id=1,
                run_id=run_id,
            )
            assert await recorder.record(stage=stage, status="completed") is not None

    await asyncio.gather(write("plan"), write("outline"), write("artifact"))

    async with host.sessions() as session:
        rows = (
            await session.execute(
                select(host.AgentHandoff).where(host.AgentHandoff.run_id == run_id)
            )
        ).scalars().all()

    assert sorted(row.seq for row in rows) == [1, 2, 3]
    assert sorted(row.stage for row in rows) == ["artifact", "outline", "plan"]
    assert all(row.user_id == host.TEST_USER_ID for row in rows)


async def test_seq_conflict_is_retried_instead_of_failing(monkeypatch):
    """强制两个写入协程读到同一 max，验证撞约束后由 ON CONFLICT 重试自愈。"""
    run_id = f"forced-{uuid.uuid4().hex[:10]}"
    barrier = asyncio.Barrier(2)
    original = agent_handoffs._next_seq
    calls = 0

    async def synced_next_seq(db, run_id_value):
        nonlocal calls
        seq = await original(db, run_id_value)
        if calls < 2:
            calls += 1
            await barrier.wait()
        return seq

    monkeypatch.setattr(agent_handoffs, "_next_seq", synced_next_seq)

    async def write(stage: str) -> None:
        async with host.sessions() as session:
            recorder = agent_handoffs.HandoffRecorder(
                session,
                user_id=host.TEST_USER_ID,
                project_id=1,
                run_id=run_id,
            )
            assert await recorder.record(stage=stage, status="completed") is not None

    await asyncio.gather(write("plan"), write("outline"))

    async with host.sessions() as session:
        rows = (
            await session.execute(
                select(host.AgentHandoff).where(host.AgentHandoff.run_id == run_id)
            )
        ).scalars().all()

    assert sorted(row.seq for row in rows) == [1, 2]
