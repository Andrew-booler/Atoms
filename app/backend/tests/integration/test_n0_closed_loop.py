"""N0 HTTP 闭环：建项目 → 生成（假 provider）→ 拿到版本 → 预览从 Git 取内容。

走真实路由（不经服务层直调），AI 边界由测试宿主的受控 provider 提供；
正文以 Git 仓库为权威，数据库不存 HTML。
"""
from sqlalchemy import text

from models.studio_versions import Studio_versions
from services import studio_output
from testing import studio_app as host

API = "/api/v1/studio"


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "闭环", "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _generate(client, project_id: int, requirement: str) -> dict:
    fixture = studio_output.fixture(requirement)
    body = {
        "requirement": requirement,
        "plan_summary": "做一个演示页",
        "outline": fixture["outline"],
    }
    response = await client.post(f"{API}/projects/{project_id}/artifact", json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def test_n0_closed_loop_create_generate_version_preview(client):
    requirement = "做一个每日饮水追踪器"
    project_id = await _create_project(client)

    built = await _generate(client, project_id, requirement)
    generated_html = built["artifact_html"]
    version_id = built["version"]["id"]
    version_no = built["version"]["version_no"]
    assert generated_html and "<html" in generated_html
    assert version_no == 1

    # 生成只产生草稿提交，不打版本 tag：版本层要用户显式“存为版本”。
    draft_detail = await client.get(f"{API}/versions/{version_id}")
    assert draft_detail.status_code == 200, draft_detail.text
    assert draft_detail.json()["tag"] is None
    assert draft_detail.json()["artifact_html"] == generated_html

    # 显式“存为版本”后才拿到不可变 tag 与版本层指针。
    saved = await client.post(f"{API}/versions/{version_id}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["tag"] == f"v{version_no}"
    assert saved.json()["on_mainline"] is True

    # 版本详情从 Git 读正文：与生成结果一致，且带上刚打出的 tag。
    detail = await client.get(f"{API}/versions/{version_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["artifact_html"] == generated_html
    assert detail.json()["tag"] == f"v{version_no}"

    # 草稿层一次用户动作一次提交，并标出是否在当前主线上。
    drafts = await client.get(f"{API}/projects/{project_id}/drafts")
    assert drafts.status_code == 200, drafts.text
    items = drafts.json()["drafts"]
    assert len(items) == 1
    assert items[0]["on_mainline"] is True

    # 项目详情回填的当前产物同样来自 Git。
    project = await client.get(f"{API}/projects/{project_id}")
    assert project.status_code == 200
    assert project.json()["current_artifact"] == generated_html
    assert project.json()["versions"][0]["tag"] == f"v{version_no}"
    assert project.json()["versions"][0]["on_mainline"] is True

    # 数据库不存正文：模型没有该字段，物理表也没有该列。
    assert not hasattr(Studio_versions, "artifact_html")
    async with host.engine.connect() as conn:
        column = await conn.scalar(
            text(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = :schema AND table_name = 'studio_versions' "
                "AND column_name = 'artifact_html'"
            ),
            {"schema": host.SCHEMA},
        )
    assert column is None


async def test_n0_save_version_twice_is_idempotent(client):
    """同一提交重复“存为版本”幂等复用，不产生新 tag、不改指向。"""
    project_id = await _create_project(client)
    built = await _generate(client, project_id, "做一个计数器")

    first = await client.post(f"{API}/versions/{built['version']['id']}/save")
    second = await client.post(f"{API}/versions/{built['version']['id']}/save")
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["tag"] == second.json()["tag"]


async def test_n0_restore_is_revertible_and_keeps_versions(client):
    """恢复历史版本=新草稿提交：旧提交仍在，指针可再恢复回去。"""
    project_id = await _create_project(client)
    first = await _generate(client, project_id, "做演示页A")
    await client.post(f"{API}/versions/{first['version']['id']}/save")
    second = await _generate(client, project_id, "做演示页B")
    await client.post(f"{API}/versions/{second['version']['id']}/save")

    restored = await client.post(
        f"{API}/projects/{project_id}/restore",
        json={"version_id": first["version"]["id"]},
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["current_version"] == first["version"]["version_no"]
    detail = await client.get(f"{API}/versions/{first['version']['id']}")
    assert detail.json()["artifact_html"] == first["artifact_html"]

    # 撤销：再恢复到第二版，内容与指针都回到恢复前。
    undone = await client.post(
        f"{API}/projects/{project_id}/restore",
        json={"version_id": second["version"]["id"]},
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["current_version"] == second["version"]["version_no"]
    back = await client.get(f"{API}/versions/{second['version']['id']}")
    assert back.json()["artifact_html"] == second["artifact_html"]


async def test_n0_version_snapshot_survives_reset_free_read(client):
    """同一进程内连续两例都从 Git 读回完整正文（每例产物根已归零重建）。"""
    project_id = await _create_project(client)
    built = await _generate(client, project_id, "做一个计数器")
    detail = await client.get(f"{API}/versions/{built['version']['id']}")
    assert detail.status_code == 200
    assert detail.json()["artifact_html"] == built["artifact_html"]
