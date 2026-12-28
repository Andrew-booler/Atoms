"""N2 手动编辑：契约 patch、安全扫描 warn/block、继承断言降级确认、丢弃。"""
import json

from sqlalchemy import select

from core import error_codes
from models.acceptance_report import AcceptanceReport
from models.studio_contract_revision import StudioContractRevision
from models.studio_versions import Studio_versions
from models.workspace_repairs import WorkspaceRepairs
from routers import studio
from schemas.acceptance import AcceptanceResult
from services import acceptance_assertions, acceptance_runner, artifact_contract
from services.acceptance_runner import RunnerOutcome
from testing import studio_app as host

API = "/api/v1/studio"

OUTLINE_2048 = {
    "title": "2048",
    "sections": [
        {"key": "score", "name": "计分", "blocks": ["当前分数", "最高分"]},
        {"key": "board", "name": "棋盘", "blocks": ["4×4 棋盘"]},
        {"key": "tiles", "name": "棋子", "blocks": ["棋子生成动画"]},
        {"key": "controls", "name": "控制", "blocks": ["重新开始"]},
    ],
    "features": [
        "4×4 棋盘",
        "分数与最高分 localStorage 持久化",
        "棋子生成动画",
        "重新开始按钮",
    ],
    "interactions": ["方向键移动并合成"],
    "seed_data": [],
}

HTML_2048 = """<!DOCTYPE html><html><head><style>
.board { position: relative; width: 400px; height: 400px; }
.tile { position: absolute; width: 80px; height: 80px; }
</style></head><body>
<div class="board" id="board"><div class="tile" style="left:0;top:0">2</div><div class="tile" style="left:80px;top:0">2</div></div>
<p>分数 <span id="score">0</span></p>
<button id="restart">重新开始</button>
</body></html>"""


class ScriptedRunner:
    """按断言 id 返回固定失败结果，不启动浏览器。"""

    name = "fake"

    def __init__(self, *, fail_ids=()):
        self.fail_ids = set(fail_ids)

    def run(self, _url, assertions, **_kwargs):
        return RunnerOutcome(
            status="ok",
            results=[
                AcceptanceResult(
                    assertion_id=item.id,
                    primitive=item.primitive,
                    origin=item.origin,
                    passed=item.id not in self.fail_ids,
                    selector=item.target or None,
                )
                for item in assertions
            ],
        )


async def _fake_preview(_db, _html, version_id, _user_id):
    return f"http://127.0.0.1:{version_id}/", {"reason": "fake"}


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "N2 手动编辑", "description": ""})
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _seed_parent(client) -> tuple[int, int]:
    project_id = await _create_project(client)
    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={"requirement": "做一个 2048 游戏", "plan_summary": "", "outline": OUTLINE_2048},
    )
    assert response.status_code == 200, response.text
    version_id = response.json()["version"]["id"]
    async with host.sessions() as session:
        version = await session.get(Studio_versions, version_id)
        studio._write_version_html(version, HTML_2048)
        await session.commit()
    return project_id, version_id


async def _seed_passed_report(project_id: int, version_id: int) -> None:
    async with host.sessions() as session:
        version = await session.get(Studio_versions, version_id)
        assertions = acceptance_assertions.derive_assertions(
            requirement="做一个 2048 游戏",
            parent_version=version,
            contract=artifact_contract.contract_from_version(version),
        )
        session.add(
            AcceptanceReport(
                user_id=host.TEST_USER_ID,
                project_id=project_id,
                iteration_id=version.iteration_id,
                version_id=version_id,
                content_sha256=version.content_sha256,
                status="passed",
                assertions_json=json.dumps(
                    [item.model_dump() for item in assertions], ensure_ascii=False
                ),
                results_json="[]",
                runner="seed",
                duration_ms=0,
            )
        )
        await session.commit()


async def _drafts(client, project_id: int) -> list[dict]:
    response = await client.get(f"{API}/projects/{project_id}/drafts")
    assert response.status_code == 200, response.text
    return response.json()["drafts"]


async def test_manual_edit_contract_patch_writes_revision_and_rejects_forbidden(client):
    project_id, parent_id = await _seed_parent(client)
    parent = (await client.get(f"{API}/versions/{parent_id}")).json()
    entry = next(
        item for item in parent["contract"]["initial_state"] if item["key"] == "tiles.count"
    )

    edited = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={
            "html": HTML_2048,
            "note": "初始棋子数改为 4",
            "contract_patch": {
                "operations": [
                    {
                        "op": "upsert",
                        "section": "initial_state",
                        "key": "tiles.count",
                        "value": dict(entry, value=4),
                    }
                ]
            },
        },
    )
    assert edited.status_code == 200, edited.text
    version_id = edited.json()["version"]["id"]

    detail = (await client.get(f"{API}/versions/{version_id}")).json()
    changed = next(
        item for item in detail["contract"]["initial_state"] if item["key"] == "tiles.count"
    )
    assert changed["value"] == 4
    assert detail["manual_edit_security"]["mode"] == "warn"

    revisions = (await client.get(f"{API}/versions/{version_id}/contract/revisions")).json()
    assert len(revisions["revisions"]) == 1
    revision = revisions["revisions"][0]
    assert revision["source"] == "manual_edit"
    assert revision["actor"] == "user"
    assert revision["changes"][0]["section"] == "initial_state"
    assert revision["changes"][0]["key"] == "tiles.count"
    assert revision["changes"][0]["before"]["value"] == 2
    assert revision["changes"][0]["after"]["value"] == 4

    async with host.sessions() as session:
        row = await session.scalar(
            select(StudioContractRevision).where(
                StudioContractRevision.version_id == version_id
            )
        )
        assert row is not None and row.user_id == host.TEST_USER_ID

    forbidden = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={
            "html": HTML_2048,
            "contract_patch": {
                "operations": [
                    {"op": "upsert", "section": "app", "key": "type", "value": {"type": "x"}}
                ]
            },
        },
    )
    assert forbidden.status_code == 422, forbidden.text
    assert forbidden.json()["code"] == error_codes.STUDIO_CONTRACT_PATCH_FORBIDDEN

    unknown_field = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={
            "html": HTML_2048,
            "contract_patch": {
                "operations": [],
                "features": [{"id": "f1"}],
            },
        },
    )
    assert unknown_field.status_code == 422, unknown_field.text
    assert unknown_field.json()["code"] == error_codes.STUDIO_CONTRACT_PATCH_FORBIDDEN

    # 白名单内但改后契约不合法（删掉 2048 必需初始值）仍被契约硬校验阻断。
    incomplete = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={
            "html": HTML_2048,
            "contract_patch": {
                "operations": [
                    {"op": "remove", "section": "initial_state", "key": "score"}
                ]
            },
        },
    )
    assert incomplete.status_code == 422, incomplete.text
    assert incomplete.json()["code"] == error_codes.STUDIO_CONTRACT_PATCH_INVALID

    # 契约 patch 只属于手动编辑；生成路径携带直接拒绝。
    generation = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "继续生成",
            "outline": OUTLINE_2048,
            "contract_patch": {
                "operations": [
                    {"op": "remove", "section": "components", "key": "game_over"}
                ]
            },
        },
    )
    assert generation.status_code == 422, generation.text
    assert generation.json()["code"] == error_codes.STUDIO_CONTRACT_PATCH_FORBIDDEN


async def test_manual_edit_security_warns_by_default_and_blocks_with_switch(client, monkeypatch):
    project_id, _parent_id = await _seed_parent(client)
    risky = HTML_2048.replace(
        "</body>", "<img src='http://127.0.0.1:9100/admin.png'></body>"
    )

    warned = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={"html": risky, "note": "引用本机资源"},
    )
    assert warned.status_code == 200, warned.text
    warned_id = warned.json()["version"]["id"]
    detail = (await client.get(f"{API}/versions/{warned_id}")).json()
    security = detail["manual_edit_security"]
    assert security["mode"] == "warn"
    assert security["blocked"] is False
    assert "internal_address" in security["hard_block_hits"]

    monkeypatch.setenv("STUDIO_MANUAL_EDIT_SECURITY_MODE", "block")
    blocked = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={"html": risky, "note": "block 开关"},
    )
    assert blocked.status_code == 422, blocked.text
    assert blocked.json()["code"] == error_codes.STUDIO_MANUAL_EDIT_BLOCKED
    assert "internal_address" in blocked.json()["details"]["hard_block_hits"]


async def test_manual_edit_regression_failure_downgrades_and_confirms_once(client, monkeypatch):
    project_id, parent_id = await _seed_parent(client)
    await _seed_passed_report(project_id, parent_id)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    monkeypatch.setattr(studio, "_try_run_preview", _fake_preview)
    acceptance_runner.set_runner(ScriptedRunner(fail_ids={"tiles_initial"}))
    try:
        submitted = await client.post(
            f"{API}/projects/{project_id}/artifact/edit",
            json={"html": HTML_2048, "note": "手动调整样式"},
        )
    finally:
        acceptance_runner.reset_runner()

    assert submitted.status_code == 409, submitted.text
    error = submitted.json()
    assert error["code"] == error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE
    assert error["details"]["acceptance"]["status"] == "unverified"
    assert error["details"]["acceptance"]["reason"] == "manual_edit_regression_failed"
    assert error["details"]["confirmable"] is True

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    draft = next(item for item in detail["versions"] if item["internal_version_no"] == 2)
    assert draft["acceptance_status"] == "unverified"

    confirmed = await client.post(
        f"{API}/projects/{project_id}/versions/{draft['id']}/acceptance/confirm",
        json={"confirm": True, "reason": "接受继承断言的回归"},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["action"] == "confirm_unverified"

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 2
    assert detail["project"]["current_version_tag"] is None


async def test_discard_returns_to_pre_edit_content_without_residual_commit(client):
    project_id, parent_id = await _seed_parent(client)
    before = await _drafts(client, project_id)

    edited = await client.post(
        f"{API}/projects/{project_id}/artifact/edit",
        json={
            "html": HTML_2048.replace("</body>", "<p>已改文案</p></body>"),
            "note": "改文案",
        },
    )
    assert edited.status_code == 200, edited.text
    edited_id = edited.json()["version"]["id"]
    assert len(await _drafts(client, project_id)) == len(before) + 1

    discarded = await client.post(
        f"{API}/projects/{project_id}/workspace/discard",
        json={"base_version_id": parent_id},
    )
    assert discarded.status_code == 200, discarded.text
    body = discarded.json()
    assert body["current_version"] == 1
    assert body["discarded_commit_sha"]

    # 主线草稿提交回到进入编辑前，不在主线留残留提交；内容回到父版本。
    after = await _drafts(client, project_id)
    assert [item["sha"] for item in after] == [item["sha"] for item in before]
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["current_artifact"] == HTML_2048
    assert detail["project"]["current_version"] == 1

    async with host.sessions() as session:
        row = await session.get(Studio_versions, edited_id)
        assert row is not None and row.snapshot_state == "discarded"
        repair = await session.scalar(
            select(WorkspaceRepairs)
            .where(
                WorkspaceRepairs.project_id == project_id,
                WorkspaceRepairs.action == "discard_edit",
            )
            .order_by(WorkspaceRepairs.id.desc())
            .limit(1)
        )
        assert repair is not None
        assert json.loads(repair.details)["base_version_id"] == parent_id
