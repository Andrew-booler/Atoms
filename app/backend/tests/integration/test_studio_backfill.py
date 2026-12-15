"""Phase 18 范围 8：历史版本回填接口集成测试。

只使用受控提供者；回填本身不调用模型。
"""
from sqlalchemy import func, select

from models.studio_iterations import StudioIteration
from models.studio_versions import Studio_versions
from testing import studio_app as host

API = "/api/v1/studio"


async def _create_project(client, name: str = "历史回填") -> int:
    response = await client.post(f"{API}/projects", json={"name": name, "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _seed_legacy_versions(project_id: int) -> list[int]:
    async with host.sessions() as session:
        versions = [
            Studio_versions(
                user_id=host.TEST_USER_ID,
                project_id=project_id,
                version_no=1,
                label="首版",
                artifact_html="<html><body>v1</body></html>",
            ),
            Studio_versions(
                user_id=host.TEST_USER_ID,
                project_id=project_id,
                version_no=2,
                label="改标题",
                revision_note="把标题改成红色",
                artifact_html="<html><body>v2</body></html>",
            ),
            Studio_versions(
                user_id=host.TEST_USER_ID,
                project_id=project_id,
                version_no=3,
                label="加功能",
                artifact_html="<html><body>v3</body></html>",
            ),
        ]
        session.add_all(versions)
        await session.commit()
        return [version.id for version in versions]


async def test_backfill_creates_iterations_once(client):
    project_id = await _create_project(client)
    version_ids = await _seed_legacy_versions(project_id)

    first = await client.post(f"{API}/projects/{project_id}/versions/backfill")
    assert first.status_code == 200
    assert first.json() == {"project_id": project_id, "scanned": 3, "created": 3, "skipped": 0}

    async with host.sessions() as session:
        iterations = (
            await session.execute(
                select(StudioIteration)
                .where(
                    StudioIteration.user_id == host.TEST_USER_ID,
                    StudioIteration.project_id == project_id,
                )
                .order_by(StudioIteration.iteration_no)
            )
        ).scalars().all()
        versions = [
            await session.get(Studio_versions, version_id) for version_id in version_ids
        ]

    assert [item.iteration_no for item in iterations] == [1, 2, 3]
    assert [item.change_kind for item in iterations] == ["initial", "revision", "feature"]
    assert [item.generation_mode for item in iterations] == ["full", "full", "full"]
    assert [item.requirement for item in iterations] == ["", "", ""]
    assert [item.feature_snapshot for item in iterations] == [None, None, None]
    assert [item.result_version_id for item in iterations] == version_ids
    assert [item.parent_version_id for item in iterations] == [None, version_ids[0], version_ids[1]]

    assert [version.iteration_id for version in versions] == [item.id for item in iterations]
    assert [version.parent_version_id for version in versions] == [None, version_ids[0], version_ids[1]]
    assert [version.change_kind for version in versions] == ["initial", "revision", "feature"]
    assert [version.generation_mode for version in versions] == ["full", "full", "full"]
    assert [version.feature_snapshot for version in versions] == [None, None, None]

    second = await client.post(f"{API}/projects/{project_id}/versions/backfill")
    assert second.status_code == 200
    assert second.json() == {"project_id": project_id, "scanned": 3, "created": 0, "skipped": 3}
    async with host.sessions() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(StudioIteration)
            .where(StudioIteration.project_id == project_id)
        )
    assert count == 3


async def test_backfill_is_isolated_by_user(client, other_headers):
    project_id = await _create_project(client)
    await _seed_legacy_versions(project_id)

    response = await client.post(
        f"{API}/projects/{project_id}/versions/backfill", headers=other_headers
    )
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"

    async with host.sessions() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(StudioIteration)
            .where(StudioIteration.project_id == project_id)
        )
    assert count == 0
