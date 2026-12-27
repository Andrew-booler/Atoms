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

    # 版本详情从 Git 读正文：与生成结果一致。
    detail = await client.get(f"{API}/versions/{version_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["artifact_html"] == generated_html

    # 项目详情回填的当前产物同样来自 Git。
    project = await client.get(f"{API}/projects/{project_id}")
    assert project.status_code == 200
    assert project.json()["current_artifact"] == generated_html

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


async def test_n0_version_snapshot_survives_reset_free_read(client):
    """同一进程内连续两例都从 Git 读回完整正文（每例产物根已归零重建）。"""
    project_id = await _create_project(client)
    built = await _generate(client, project_id, "做一个计数器")
    detail = await client.get(f"{API}/versions/{built['version']['id']}")
    assert detail.status_code == 200
    assert detail.json()["artifact_html"] == built["artifact_html"]
