"""验收-集成-01/02/03/04：版本门禁与坏补丁判定。

AI 边界仍由测试宿主固定 provider；浏览器边界替换为 fake runner，
只验证门禁语义与持久化，不启动真实浏览器。
"""
import json

from sqlalchemy import select

from models.acceptance_report import AcceptanceReport
from models.studio_versions import Studio_versions
from routers import studio
from schemas.acceptance import AcceptanceResult
from services import acceptance_assertions, acceptance_runner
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
    """按 preview_url 中的版本 id 返回固定结果，不启动浏览器。"""

    name = "fake"

    def __init__(self, *, fail_ids=(), fail_by_version=None):
        self.fail_ids = set(fail_ids)
        self.fail_by_version = {int(key): set(value) for key, value in (fail_by_version or {}).items()}

    @staticmethod
    def _version_id(url: str) -> int:
        try:
            return int(url.rsplit(":", 1)[-1].strip("/"))
        except (TypeError, ValueError):
            return 0

    def run(self, url, assertions, **_kwargs):
        version_id = self._version_id(url)
        failed = self.fail_ids | self.fail_by_version.get(version_id, set())
        return RunnerOutcome(
            status="ok",
            results=[
                AcceptanceResult(
                    assertion_id=item.id,
                    primitive=item.primitive,
                    origin=item.origin,
                    passed=item.id not in failed,
                    selector=item.target or None,
                )
                for item in assertions
            ],
        )


async def _fake_preview(_db, _html, version_id, _user_id):
    return f"http://127.0.0.1:{version_id}/", {"reason": "fake"}


async def _fake_unavailable_preview(_db, _html, _version_id, _user_id):
    return None, {"reason": "sandbox_unavailable"}


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "验收门禁", "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _seed_parent(client, *, requirement: str = "做一个 2048 游戏") -> tuple[int, int]:
    """在验收关闭状态下创建一个父版本，并把产物替换为 2048 fixture。"""
    project_id = await _create_project(client)
    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={"requirement": requirement, "plan_summary": "", "outline": OUTLINE_2048},
    )
    assert response.status_code == 200, response.text
    version_id = response.json()["version"]["id"]
    async with host.sessions() as session:
        version = await session.get(Studio_versions, version_id)
        version.artifact_html = HTML_2048
        await session.commit()
    return project_id, version_id


async def _seed_passed_report(project_id: int, version_id: int) -> None:
    async with host.sessions() as session:
        version = await session.get(Studio_versions, version_id)
        assertions = acceptance_assertions.derive_assertions(
            requirement="做一个 2048 游戏", parent_version=version
        )
        session.add(
            AcceptanceReport(
                user_id=host.TEST_USER_ID,
                project_id=project_id,
                iteration_id=version.iteration_id,
                version_id=version_id,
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


async def _reports(version_id: int) -> list[AcceptanceReport]:
    async with host.sessions() as session:
        rows = await session.execute(
            select(AcceptanceReport)
            .where(AcceptanceReport.version_id == version_id)
            .order_by(AcceptanceReport.id.desc())
        )
        return list(rows.scalars().all())


def _install(monkeypatch, runner, preview=_fake_preview):
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    monkeypatch.setattr(studio, "_try_run_preview", preview)
    acceptance_runner.set_runner(runner)


async def test_acceptance_passed_advances_current_version(client, monkeypatch):
    project_id = await _create_project(client)
    _install(monkeypatch, ScriptedRunner())
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={"requirement": "做一个 2048 游戏", "plan_summary": "", "outline": OUTLINE_2048},
        )
    finally:
        acceptance_runner.reset_runner()

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert body["project"]["current_version"] == 1

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert detail["versions"][0]["acceptance_status"] == "passed"
    reports = await _reports(body["version"]["id"])
    assert [row.status for row in reports] == ["passed"]
    assert reports[0].runner == "fake"


async def test_acceptance_failure_keeps_draft_and_returns_409(client, monkeypatch):
    project_id = await _create_project(client)
    _install(monkeypatch, ScriptedRunner(fail_ids={"tiles_initial"}))
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={"requirement": "做一个 2048 游戏", "plan_summary": "", "outline": OUTLINE_2048},
        )
    finally:
        acceptance_runner.reset_runner()

    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_FAILED"
    assert error["details"]["acceptance"]["failed"][0]["id"] == "tiles_initial"
    assert error["details"]["confirmable"] is False
    # 首轮失败后自动回注证据重试一次；重试仍失败才返回 409。
    assert error["details"]["acceptance"]["attempts"] == 2
    assert error["details"]["acceptance"]["retried"] is True

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] in (None, 0)
    assert len(detail["versions"]) == 1
    assert detail["versions"][0]["acceptance_status"] == "failed"
    reports = await _reports(detail["versions"][0]["id"])
    assert [row.status for row in reports] == ["failed", "failed"]
    assert [row.attempt for row in reports] == [2, 1]
    assert reports[0].retry_of_report_id == reports[1].id


async def test_acceptance_unavailable_returns_409_and_unverified(client, monkeypatch):
    project_id = await _create_project(client)
    _install(monkeypatch, ScriptedRunner(), preview=_fake_unavailable_preview)
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={"requirement": "做一个 2048 游戏", "plan_summary": "", "outline": OUTLINE_2048},
        )
    finally:
        acceptance_runner.reset_runner()

    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_UNAVAILABLE"
    assert error["details"]["acceptance"]["status"] == "unverified"
    assert error["details"]["confirmable"] is True

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] in (None, 0)
    assert detail["versions"][0]["acceptance_status"] == "unverified"
    reports = await _reports(detail["versions"][0]["id"])
    assert [row.status for row in reports] == ["unverified"]


async def test_label_only_patch_is_rejected_by_differential(client, monkeypatch):
    project_id, parent_id = await _seed_parent(client)
    await _seed_passed_report(project_id, parent_id)
    # 父子都通过相同断言：没有区分度，必须判失败。
    _install(monkeypatch, ScriptedRunner())
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "把分数显示改成 100 分",
                "outline": OUTLINE_2048,
                "base_version_id": parent_id,
                "change_kind": "revision",
                "revision_note": "把分数显示改成 100 分",
                "generation_mode": "fallback",
            },
        )
    finally:
        acceptance_runner.reset_runner()

    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_FAILED"
    failed = error["details"]["acceptance"]["failed"]
    assert any(item["id"] == "score_expected" and item["error"] == "no_differentiation" for item in failed)

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert len(detail["versions"]) == 2
    draft = next(item for item in detail["versions"] if item["version_no"] == 2)
    assert draft["acceptance_status"] == "failed"


async def test_not_applicable_requires_confirmation_then_publishes_without_passed_badge(
    client, monkeypatch
):
    project_id, parent_id = await _seed_parent(client)
    _install(monkeypatch, ScriptedRunner())
    try:
        blocked = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "手动编辑源码",
                "html": HTML_2048.replace("</body>", "<p>新文案</p></body>"),
                "note": "把标题改成红色",
                "base_version_id": parent_id,
            },
        )
        assert blocked.status_code == 409, blocked.text
        error = blocked.json()
        assert error["code"] == "STUDIO_ACCEPTANCE_UNAVAILABLE"
        assert error["details"]["acceptance"]["status"] == "not_applicable"
        assert error["details"]["confirmable"] is True

        confirmed = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "手动编辑源码",
                "html": HTML_2048.replace("</body>", "<p>新文案</p></body>"),
                "note": "把标题改成红色",
                "base_version_id": parent_id,
                "confirm_acceptance": True,
            },
        )
    finally:
        acceptance_runner.reset_runner()

    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["version"]["acceptance_status"] == "not_applicable"
    # 第一次被阻断的草稿仍然保留，因此确认后的版本号不是固定的 2。
    assert body["project"]["current_version"] == body["version"]["version_no"]
    assert "验收通过" not in body["message"]["content"]
    reports = await _reports(body["version"]["id"])
    assert [row.status for row in reports] == ["not_applicable"]
