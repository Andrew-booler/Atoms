"""Phase 18 范围 7：版本详情接口集成测试。

AI 边界由测试宿主的受控提供者返回固定结果；不调用真实模型。
"""
import json

from models.studio_versions import Studio_versions
from testing import studio_app as host

API = "/api/v1/studio"


def _outline(*features: str) -> dict:
    return {
        "title": "饮水",
        "sections": [{"name": "首页", "blocks": []}],
        "features": list(features),
        "interactions": [],
        "seed_data": [],
    }


async def _create_project(client, name: str = "版本详情") -> int:
    response = await client.post(f"{API}/projects", json={"name": name, "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _create_version(client, project_id: int, **payload) -> dict:
    response = await client.post(f"{API}/projects/{project_id}/changes", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


async def test_version_detail_includes_contract_and_diff(client):
    project_id = await _create_project(client)
    first = await _create_version(
        client,
        project_id,
        requirement="记录每日饮水",
        plan_summary="做一个饮水追踪器",
        outline=_outline("记录饮水量", "导出报表"),
    )
    second = await _create_version(
        client,
        project_id,
        requirement="新增夜间模式",
        plan_summary="做一个饮水追踪器",
        outline=_outline("记录饮水量", "夜间模式"),
        base_version_id=first["version"]["id"],
        change_kind="feature",
        # 旧功能被移除且需求未说明：先确认再发布（Phase 18 批次 9 起阻断发布）。
        confirm_feature_removal=True,
    )

    response = await client.get(
        f"{API}/versions/{second['version']['id']}",
        params={"project_id": project_id},
    )
    assert response.status_code == 200
    body = response.json()

    assert body["change_kind"] == "feature"
    assert body["generation_mode"] == "full"
    assert body["requirement"] == "新增夜间模式"
    assert body["plan_summary"] == "做一个饮水追踪器"
    assert body["outline"]["title"] == "饮水"
    assert body["feature_snapshot_status"] == "stored"
    assert [item["label"] for item in body["feature_snapshot"]["features"]] == [
        "记录饮水量",
        "夜间模式",
        "首页",
    ]
    assert body["previous_version"]["id"] == first["version"]["id"]
    assert body["previous_version"]["version_no"] == 1
    assert body["feature_diff_reason"] is None
    assert [item["label"] for item in body["feature_diff"]["added"]] == ["夜间模式"]
    assert [item["label"] for item in body["feature_diff"]["removed"]] == ["导出报表"]
    assert body["feature_diff"]["kept_count"] >= 1


async def test_version_detail_legacy_missing_snapshot_is_explicit(client):
    project_id = await _create_project(client)
    async with host.sessions() as session:
        legacy = Studio_versions(
            user_id=host.TEST_USER_ID,
            project_id=project_id,
            version_no=1,
            label="旧版本",
            artifact_html="<html><body>旧</body></html>",
        )
        session.add(legacy)
        await session.commit()
        legacy_id = legacy.id

    response = await client.get(f"{API}/versions/{legacy_id}", params={"project_id": project_id})
    assert response.status_code == 200
    body = response.json()

    assert body["feature_snapshot"] is None
    assert body["feature_snapshot_status"] == "missing"
    assert body["feature_diff"] is None
    assert body["feature_diff_reason"] == "current_snapshot_missing"
    assert body["outline"] is None
    assert body["requirement"] is None
    assert body["change_kind"] is None
    assert body["generation_mode"] is None


async def test_version_detail_is_isolated_by_user_and_project(client, other_headers):
    project_id = await _create_project(client)
    created = await _create_version(
        client,
        project_id,
        requirement="记录每日饮水",
        plan_summary="做一个饮水追踪器",
        outline=_outline("记录饮水量"),
    )
    version_id = created["version"]["id"]

    others = await client.get(f"{API}/versions/{version_id}", headers=other_headers)
    assert others.status_code == 404

    another_project = await _create_project(client, "另一个项目")
    wrong_project = await client.get(
        f"{API}/versions/{version_id}", params={"project_id": another_project}
    )
    assert wrong_project.status_code == 404
    assert wrong_project.json()["code"] == "RESOURCE_NOT_FOUND"

    async with host.sessions() as session:
        stored = await session.get(Studio_versions, version_id)
    assert stored is not None
    assert json.loads(stored.feature_snapshot)["features"]
