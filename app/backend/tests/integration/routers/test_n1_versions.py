"""N1 接口：版本卡只以标签名标识、草稿单独可列、验收报告内容指纹不匹配拒绝推进。"""
import json
import subprocess

from sqlalchemy import select

from core.workspace import project_repo_dir, resolve_artifact_root
from models.acceptance_report import AcceptanceReport
from models.studio_versions import Studio_versions
from models.workspace_repairs import WorkspaceRepairs
from services import studio_output
from testing import studio_app as host

API = "/api/v1/studio"


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "N1 版本卡", "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _generate(client, project_id: int, requirement: str) -> dict:
    fixture = studio_output.fixture(requirement)
    response = await client.post(
        f"{API}/projects/{project_id}/artifact",
        json={
            "requirement": requirement,
            "plan_summary": "做一个演示页",
            "outline": fixture["outline"],
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_version_cards_list_only_tagged_versions_and_keep_drafts_separate(client):
    project_id = await _create_project(client)
    first = await _generate(client, project_id, "做演示页A")
    second = await _generate(client, project_id, "做演示页B")

    # 未存为版本：版本卡列表为空，草稿列表逐条可列（内容未变时复用同一提交）。
    empty = await client.get(f"{API}/projects/{project_id}/versions")
    assert empty.status_code == 200, empty.text
    assert empty.json()["versions"] == []
    drafts = await client.get(f"{API}/projects/{project_id}/drafts")
    draft_count = len(drafts.json()["drafts"])
    assert draft_count >= 1

    saved = await client.post(f"{API}/versions/{first['version']['id']}/save")
    assert saved.status_code == 200, saved.text
    assert saved.json()["tag"] == "v1"

    cards = await client.get(f"{API}/projects/{project_id}/versions")
    assert cards.status_code == 200, cards.text
    versions = cards.json()["versions"]
    assert [item["tag"] for item in versions] == ["v1"]
    card = versions[0]
    assert card["id"] == first["version"]["id"]
    assert card["created_at"]
    assert card["change_kind"] == first["version"]["change_kind"]
    assert card["acceptance_status"] == first["version"]["acceptance_status"]
    assert card["on_mainline"] is True
    # 对外只给标签名与内部排序字段，不再暴露确认序/行号作为版本号。
    assert "version_no" not in card and "confirmed_no" not in card
    assert card["internal_version_no"] == first["version"]["internal_version_no"]

    # 版本数只计已存为版本：此时有两条版本行（一条已存、一条仍是草稿），摘要计数应为 1。
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["version_count"] == 1

    # 第二条仍是草稿：不进版本卡列表，草稿列表条数不变。
    assert second["version"]["tag"] is None
    drafts_after = await client.get(f"{API}/projects/{project_id}/drafts")
    assert len(drafts_after.json()["drafts"]) == draft_count


async def test_restore_records_tags_and_preserves_cut_commit(client):
    """恢复只移动指针、不改 tag：审计记前后 tag，被切走的提交保留为旁支、可再恢复。"""
    project_id = await _create_project(client)
    built = await _generate(client, project_id, "做演示页")
    first_id = built["version"]["id"]
    saved = await client.post(f"{API}/versions/{first_id}/save")
    assert saved.json()["tag"] == "v1"

    html_b = "<!DOCTYPE html><html><body><h1>第二版内容</h1></body></html>"
    edited = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={"html": html_b, "note": "换标题"},
    )
    assert edited.status_code == 200, edited.text
    second_id = edited.json()["version"]["id"]
    assert edited.json()["version"]["tag"] is None

    restored = await client.post(
        f"{API}/projects/{project_id}/restore", json={"version_id": first_id}
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["current_version_tag"] == "v1"
    assert restored.json()["current_version"] == built["version"]["internal_version_no"]

    # 被切走的提交挂在保留 ref 下，不因指针移走而丢失。
    repo = project_repo_dir(resolve_artifact_root(), host.TEST_USER_ID, project_id)
    refs = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref", "refs/atoms/aside"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert refs.returncode == 0 and refs.stdout.strip()

    async with host.sessions() as session:
        repair = await session.scalar(
            select(WorkspaceRepairs)
            .where(
                WorkspaceRepairs.project_id == project_id,
                WorkspaceRepairs.action == "restore_version",
            )
            .order_by(WorkspaceRepairs.id.desc())
            .limit(1)
        )
        details = json.loads(repair.details)
        assert details["to_version_tag"] == "v1"
        assert details["from_version_tag"] is None
        assert "from_version_no" not in details and "to_version_no" not in details

    # 再恢复回去：草稿版本没有 tag，内容回到第二版。
    undone = await client.post(
        f"{API}/projects/{project_id}/restore", json={"version_id": second_id}
    )
    assert undone.status_code == 200, undone.text
    assert undone.json()["current_version_tag"] is None
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["current_artifact"] == html_b


async def test_acceptance_decision_rejects_report_with_other_content_sha(client):
    project_id = await _create_project(client)
    built = await _generate(client, project_id, "做计数器")
    version_id = built["version"]["id"]

    async with host.sessions() as session:
        version = await session.scalar(
            select(Studio_versions).where(Studio_versions.id == version_id)
        )
        assert version is not None and version.content_sha256
        version.acceptance_status = "failed"
        report = AcceptanceReport(
            user_id=host.TEST_USER_ID,
            project_id=project_id,
            version_id=version_id,
            content_sha256="sha-from-other-content",
            status="failed",
            assertions_json=json.dumps([{"id": "x"}], ensure_ascii=False),
            results_json="[]",
            runner="fake",
            duration_ms=1,
            attempt=1,
            deleted_assertions_json="[]",
        )
        session.add(report)
        await session.commit()

    response = await client.post(
        f"{API}/projects/{project_id}/versions/{version_id}/acceptance/decision",
        json={"action": "risk_publish", "reason": "内容已换过", "confirm": True},
    )
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "STUDIO_ACCEPTANCE_REPORT_MISMATCH"

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    # 报告与内容对不上时不推进指针（生成已把指针放在该草稿上，保持不动）。
    assert detail["project"]["current_version"] == built["version"]["internal_version_no"]
    assert detail["project"]["current_version_tag"] is None
