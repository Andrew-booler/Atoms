"""N0 HTTP 闭环：建项目 → 生成（假 provider）→ 拿到版本 → 预览从 Git 取内容。

走真实路由（不经服务层直调），AI 边界由测试宿主的受控 provider 提供；
正文以 Git 仓库为权威，数据库不存 HTML；版本号按“存为版本”的确认序递增。
"""
import subprocess

from sqlalchemy import select, text

from core.workspace import project_repo_dir, resolve_artifact_root
from models.studio_versions import Studio_versions
from models.workspace_repairs import WorkspaceRepairs
from services import studio_output, workspace_selfcheck
from services.snapshot import SnapshotService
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
    # 草稿不占版本号：生成后没有 confirmed_no，也没有 tag。
    assert built["version"]["confirmed_no"] is None
    assert built["version"]["tag"] is None

    # 生成只产生草稿提交，不打版本 tag：版本层要用户显式“存为版本”。
    draft_detail = await client.get(f"{API}/versions/{version_id}")
    assert draft_detail.status_code == 200, draft_detail.text
    assert draft_detail.json()["tag"] is None
    assert draft_detail.json()["confirmed_no"] is None
    assert draft_detail.json()["artifact_html"] == generated_html

    # 显式“存为版本”后才拿到版本号、不可变 tag 与版本层指针。
    saved = await client.post(f"{API}/versions/{version_id}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["confirmed_no"] == 1
    assert saved.json()["tag"] == "v1"
    assert saved.json()["on_mainline"] is True

    # 版本详情从 Git 读正文：与生成结果一致，且带上刚打出的 tag。
    detail = await client.get(f"{API}/versions/{version_id}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["artifact_html"] == generated_html
    assert detail.json()["tag"] == "v1"
    assert detail.json()["confirmed_no"] == 1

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
    assert project.json()["versions"][0]["tag"] == "v1"
    assert project.json()["versions"][0]["confirmed_no"] == 1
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
    assert first.json()["confirmed_no"] == second.json()["confirmed_no"] == 1


async def test_n0_version_no_follows_confirmation_order(client):
    """多轮草稿后第一次存为版本得 v1，第二次确认得 v2；草稿行号不参与版本号。"""
    project_id = await _create_project(client)
    drafts = [
        await _generate(client, project_id, requirement)
        for requirement in ("做演示页A", "做演示页B", "做演示页C")
    ]
    for draft in drafts:
        assert draft["version"]["confirmed_no"] is None
        assert draft["version"]["tag"] is None

    first = await client.post(f"{API}/versions/{drafts[2]['version']['id']}/save")
    assert first.status_code == 200, first.text
    assert first.json()["confirmed_no"] == 1
    assert first.json()["tag"] == "v1"
    # 草稿行号仍是动作序（第 3 次动作），但版本号是确认序。
    assert first.json()["version_no"] == 3

    second = await client.post(f"{API}/versions/{drafts[0]['version']['id']}/save")
    assert second.status_code == 200, second.text
    assert second.json()["confirmed_no"] == 2
    assert second.json()["tag"] == "v2"
    assert second.json()["version_no"] == 1

    detail = await client.get(f"{API}/versions/{drafts[2]['version']['id']}")
    assert detail.json()["confirmed_no"] == 1
    assert detail.json()["tag"] == "v1"


async def test_n0_startup_selfcheck_runs_on_lifespan(client):
    """测试宿主与生产共用启动自检：启动即执行一次，且不阻断启动。"""
    summary = workspace_selfcheck.LAST_RUN
    assert summary is not None
    assert summary["started_at"] and summary["finished_at"]
    # 本轮启动前 schema 刚重建，没有项目；能跑出 0 说明确实在启动时执行过。
    assert summary["projects"] == 0
    assert summary["errors"] == 0


async def test_n0_manual_reconcile_reports_tag_drift_without_fixing(client):
    """手动对账入口：报告 tag 漂移与被强改，登记审计，但不移动任何 tag。"""
    project_id = await _create_project(client)
    built = await _generate(client, project_id, "做计数器")
    version_id = built["version"]["id"]
    await client.post(f"{API}/versions/{version_id}/save")

    # 直接在仓库里再提交一次内容，然后把 v1 强改到新提交上（模拟仓库被外部改写）。
    repo = project_repo_dir(resolve_artifact_root(), host.TEST_USER_ID, project_id)
    svc = SnapshotService(repo)
    forced, _ = svc.commit("<html>external rewrite</html>")
    subprocess.run(
        ["git", "-C", str(repo), "tag", "-f", "v1", forced],
        check=True,
        capture_output=True,
    )

    response = await client.post(f"{API}/projects/{project_id}/workspace/reconcile")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["tag_drift_version_ids"] == [version_id]
    assert body["tag_rewritten"] == ["v1"]
    assert body["audited"] >= 2

    # 只报告不修：tag 仍指向被强改后的提交。
    assert svc.tag_sha("v1") == forced
    async with host.sessions() as session:
        rows = (
            await session.execute(
                select(WorkspaceRepairs).where(
                    WorkspaceRepairs.project_id == project_id,
                    WorkspaceRepairs.user_id == host.TEST_USER_ID,
                )
            )
        ).scalars().all()
    assert {"tag_drift", "tag_rewritten"} <= {row.action for row in rows}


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
