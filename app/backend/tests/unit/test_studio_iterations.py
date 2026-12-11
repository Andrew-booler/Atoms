"""Phase 18 批次 1：Iteration 模型、版本扩展字段与持久化隔离测试。

使用 SQLite 内存库验证确定性行为，不连接真实 PostgreSQL、不调用真实 AI。
"""
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from core.database import Base
from models.studio_iterations import (
    CHANGE_KIND_FEATURE,
    CHANGE_KIND_INITIAL,
    CHANGE_KIND_MANUAL_EDIT,
    CHANGE_KIND_REVISION,
    StudioIteration,
)
from models.studio_versions import Studio_versions
from services.studio_iterations import (
    StudioIterationsService,
    classify_change_kind,
    version_fields,
)


@pytest_asyncio.fixture
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync: Base.metadata.create_all(
                sync, tables=[StudioIteration.__table__, Studio_versions.__table__]
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as db:
        yield db
    await engine.dispose()


def test_classify_change_kind_prefers_manual_edit():
    assert (
        classify_change_kind(
            base_version_id=3, revision_note="把标题改成红色", manual_edit=True
        )
        == CHANGE_KIND_MANUAL_EDIT
    )


def test_classify_change_kind_uses_revision_note_before_parent_version():
    assert (
        classify_change_kind(base_version_id=3, revision_note="补充导出按钮")
        == CHANGE_KIND_REVISION
    )
    # 空白修改意见不算 revision。
    assert classify_change_kind(base_version_id=3, revision_note="   ") == CHANGE_KIND_FEATURE


def test_classify_change_kind_feature_and_initial():
    assert classify_change_kind(base_version_id=3) == CHANGE_KIND_FEATURE
    assert classify_change_kind() == CHANGE_KIND_INITIAL


def test_version_model_exposes_iteration_columns():
    columns = set(Studio_versions.__table__.columns.keys())
    assert {
        "iteration_id",
        "parent_version_id",
        "outline_json",
        "revision_note",
        "feature_snapshot",
        "change_kind",
        "generation_mode",
    } <= columns


async def test_create_iteration_persists_json_and_increments(session):
    service = StudioIterationsService(session)

    first = await service.create_iteration(
        user_id="u1",
        project_id=1,
        change_kind=CHANGE_KIND_FEATURE,
        requirement="在现有页面上新增导出功能",
        plan={"summary": "计划", "steps": []},
        outline={"title": "页面", "features": ["导出"]},
        parent_version_id=7,
        summary="新增导出",
        context_manifest={"layers": {"L0": 1200}},
        feature_snapshot=[{"key": "export"}],
    )
    second = await service.create_iteration(
        user_id="u1",
        project_id=1,
        change_kind=CHANGE_KIND_INITIAL,
        requirement="做一个记账本",
    )

    assert first.iteration_no == 1
    assert second.iteration_no == 2
    assert first.plan_payload() == {"summary": "计划", "steps": []}
    assert first.outline_payload() == {"title": "页面", "features": ["导出"]}
    assert first.context_manifest_dict() == {"layers": {"L0": 1200}}
    assert first.feature_snapshot_payload() == [{"key": "export"}]
    assert first.parent_version_id == 7
    assert first.result_version_id is None

    await session.commit()
    assert await service.get_iteration(first.id, user_id="u1", project_id=1) is not None


async def test_queries_are_scoped_by_user_and_project(session):
    service = StudioIterationsService(session)
    mine = await service.create_iteration(
        user_id="u1",
        project_id=1,
        change_kind=CHANGE_KIND_INITIAL,
        requirement="项目一",
    )
    other_user = await service.create_iteration(
        user_id="u2",
        project_id=1,
        change_kind=CHANGE_KIND_INITIAL,
        requirement="他人的项目一",
    )
    other_project = await service.create_iteration(
        user_id="u1",
        project_id=2,
        change_kind=CHANGE_KIND_INITIAL,
        requirement="项目二",
    )
    await session.commit()

    listed = await service.list_iterations(user_id="u1", project_id=1)
    assert [item.id for item in listed["items"]] == [mine.id]
    assert listed["total"] == 1

    assert await service.get_iteration(other_user.id, user_id="u1", project_id=1) is None
    latest = await service.latest_iteration(user_id="u1", project_id=2)
    assert latest is not None
    assert latest.id == other_project.id


async def test_set_result_version_only_updates_own_iteration(session):
    service = StudioIterationsService(session)
    mine = await service.create_iteration(
        user_id="u1",
        project_id=1,
        change_kind=CHANGE_KIND_FEATURE,
        requirement="新增功能",
    )
    other = await service.create_iteration(
        user_id="u2",
        project_id=1,
        change_kind=CHANGE_KIND_FEATURE,
        requirement="他人新增功能",
    )
    await session.commit()

    updated = await service.set_result_version(mine.id, 99, user_id="u1", project_id=1)
    assert updated is not None
    assert updated.result_version_id == 99

    denied = await service.set_result_version(other.id, 88, user_id="u1", project_id=1)
    assert denied is None


async def test_create_rejects_unknown_change_kind(session):
    with pytest.raises(ValueError):
        await StudioIterationsService(session).create_iteration(
            user_id="u1",
            project_id=1,
            change_kind="unknown",
            requirement="非法模式",
        )


async def test_create_rejects_unknown_generation_mode(session):
    with pytest.raises(ValueError):
        await StudioIterationsService(session).create_iteration(
            user_id="u1",
            project_id=1,
            change_kind=CHANGE_KIND_INITIAL,
            generation_mode="unknown",
            requirement="非法生成方式",
        )


async def test_version_fields_maps_iteration_metadata(session):
    iteration = await StudioIterationsService(session).create_iteration(
        user_id="u1",
        project_id=1,
        change_kind=CHANGE_KIND_REVISION,
        generation_mode="section_patch",
        requirement="修改意见",
        revision_note="把标题改成红色",
        outline={"title": "页面"},
        feature_snapshot={"features": ["标题"]},
    )

    fields = version_fields(iteration)
    assert fields["iteration_id"] == iteration.id
    assert fields["change_kind"] == CHANGE_KIND_REVISION
    assert fields["generation_mode"] == "section_patch"
    assert fields["revision_note"] == "把标题改成红色"
    assert fields["parent_version_id"] is None
    assert fields["outline_json"] == iteration.outline_json
    assert fields["feature_snapshot"] == iteration.feature_snapshot
