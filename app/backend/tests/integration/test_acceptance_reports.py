"""验收第二批集成测试：报告查询、失败终态决策、自动重试与删除断言确认。

除真实链路用例外，浏览器边界仍替换为 fake runner，AI 输出由测试宿主固定。
"""
import json
import os
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from models.acceptance_decision import AcceptanceDecision
from models.acceptance_report import AcceptanceReport
from routers import studio
from schemas.acceptance import AcceptanceResult
from services import acceptance_runner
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
<div id="best-score">0</div><div class="board" id="board"><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="cell"></div><div class="tile" style="left:0;top:0">2</div><div class="tile" style="left:80px;top:0">2</div></div>
<p>分数 <span id="score">0</span></p>
<button id="restart">重新开始</button>
</body></html>"""

HTML_2048_SCORE_100 = HTML_2048.replace('id="score">0<', 'id="score">100<')

#: 契约声明 .tile，但产物没有渲染棋子：必须判定失败，不允许记 not_applicable。
HTML_2048_NO_TILES = HTML_2048.replace(
    '<div class="tile" style="left:0;top:0">2</div>'
    '<div class="tile" style="left:80px;top:0">2</div>',
    "",
)

#: 简单非 2048 页面：只有静态标题与一条记录，不含计分/棋盘/棋子等可推导语义。
HTML_LEDGER = (
    "<!DOCTYPE html><html><body><h1>记账本</h1>"
    "<ul><li>早餐 12 元</li></ul></body></html>"
)


class ScriptedRunner:
    """按断言 id 返回固定结果，不启动浏览器。"""

    name = "fake"

    def __init__(self, *, fail_ids=(), calls_fail_times=None):
        self.fail_ids = set(fail_ids)
        #: 只在前 N 次调用里失败，用于验证“证据重试后通过”。
        self.calls_fail_times = calls_fail_times
        self.calls = 0

    def run(self, url, assertions, **_kwargs):
        self.calls += 1
        failed = set(self.fail_ids)
        if self.calls_fail_times is not None and self.calls > self.calls_fail_times:
            failed = set()
        return RunnerOutcome(
            status="ok",
            results=[
                AcceptanceResult(
                    assertion_id=item.id,
                    primitive=item.primitive,
                    origin=item.origin,
                    passed=item.id not in failed,
                    selector=item.target or None,
                    expected="fixture-expected",
                    actual="fixture-actual",
                )
                for item in assertions
            ],
        )


async def _fake_preview(_db, _html, version_id, _user_id):
    return f"http://127.0.0.1:{version_id}/", {"reason": "fake"}


def _install(monkeypatch, runner):
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    monkeypatch.setattr(studio, "_try_run_preview", _fake_preview)
    acceptance_runner.set_runner(runner)


@pytest.fixture(autouse=True)
def _restore_runner():
    yield
    acceptance_runner.reset_runner()


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "验收第二批", "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _seed_passed_parent(client, monkeypatch) -> tuple[int, int]:
    """用真实门禁（fake runner）生成一个 passed 父版本。"""
    project_id = await _create_project(client)
    _install(monkeypatch, ScriptedRunner())
    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "做一个 2048 游戏",
            "html": HTML_2048,
            "note": "做一个 2048 游戏",
            "outline": OUTLINE_2048,
        },
    )
    assert response.status_code == 200, response.text
    return project_id, response.json()["version"]["id"]


async def _seed_failed_draft(client, monkeypatch) -> tuple[int, int]:
    project_id = await _create_project(client)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "0")
    _install(monkeypatch, ScriptedRunner(fail_ids={"tiles_initial"}))
    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "做一个 2048 游戏",
            "outline": OUTLINE_2048,
            "revision_note": "做一个 2048 游戏",
        },
    )
    assert response.status_code == 409, response.text
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    return project_id, detail["versions"][0]["id"]


async def _reports(version_id: int) -> list[AcceptanceReport]:
    async with host.sessions() as session:
        rows = await session.execute(
            select(AcceptanceReport)
            .where(AcceptanceReport.version_id == version_id)
            .order_by(AcceptanceReport.id.desc())
        )
        return list(rows.scalars().all())


async def _decisions(version_id: int) -> list[AcceptanceDecision]:
    async with host.sessions() as session:
        rows = await session.execute(
            select(AcceptanceDecision)
            .where(AcceptanceDecision.version_id == version_id)
            .order_by(AcceptanceDecision.id.desc())
        )
        return list(rows.scalars().all())


async def test_acceptance_report_api_returns_assertions_and_evidence(client, monkeypatch):
    project_id, version_id = await _seed_passed_parent(client, monkeypatch)

    response = await client.get(f"{API}/projects/{project_id}/versions/{version_id}/acceptance")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["reports"]) == 1
    report = body["reports"][0]
    assert report["status"] == "passed"
    assert report["content_sha256"], "报告必须绑定产物内容指纹"
    assert report["attempt"] == 1
    assert report["retry_of_report_id"] is None
    assert report["assertions"], "报告必须包含断言"
    assert report["results"], "报告必须包含逐条最小证据"
    assert report["results"][0]["expected"] == "fixture-expected"
    assert report["results"][0]["actual"] == "fixture-actual"
    assert report["deleted_assertions"] == []
    assert "html" not in json.dumps(body, ensure_ascii=False).lower()


async def test_acceptance_report_api_is_isolated_by_user(client, monkeypatch, other_headers):
    project_id, version_id = await _seed_passed_parent(client, monkeypatch)
    url = f"{API}/projects/{project_id}/versions/{version_id}/acceptance"

    other = await client.get(url, headers=other_headers)
    assert other.status_code == 404
    assert other.json()["code"] == "RESOURCE_NOT_FOUND"

    missing = await client.get(f"{API}/projects/{project_id}/versions/99999/acceptance")
    assert missing.status_code == 404


async def test_failed_acceptance_retries_once_with_evidence_then_passes(client, monkeypatch):
    project_id = await _create_project(client)
    runner = ScriptedRunner(fail_ids={"tiles_initial"}, calls_fail_times=1)
    _install(monkeypatch, runner)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "做一个 2048 游戏",
            "outline": OUTLINE_2048,
            "revision_note": "做一个 2048 游戏",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert body["project"]["current_version"] == body["version"]["internal_version_no"]
    reports = await _reports(body["version"]["id"])
    assert [row.status for row in reports] == ["passed", "failed"]
    assert [row.attempt for row in reports] == [2, 1]
    assert reports[0].retry_of_report_id == reports[1].id


async def test_retry_can_be_disabled_by_limit(client, monkeypatch):
    project_id, version_id = await _seed_failed_draft(client, monkeypatch)

    reports = await _reports(version_id)
    assert [row.status for row in reports] == ["failed"]
    assert reports[0].attempt == 1


async def test_failed_decision_requires_confirmation_and_audits_risk_publish(client, monkeypatch):
    project_id, version_id = await _seed_failed_draft(client, monkeypatch)
    url = f"{API}/projects/{project_id}/versions/{version_id}/acceptance/decision"

    rejected = await client.post(url, json={"action": "risk_publish", "reason": "先上线"})
    assert rejected.status_code == 422
    assert rejected.json()["details"]["reason"] == "risk_publish_requires_confirmation"

    confirmed = await client.post(
        url, json={"action": "risk_publish", "reason": "业务方确认先上线", "confirm": True}
    )
    assert confirmed.status_code == 200, confirmed.text
    decision = confirmed.json()
    assert decision["action"] == "risk_publish"
    assert decision["version_id"] == version_id
    # 草稿尚未“存为版本”，对外版本标识为空；指针已推进到该草稿内容。
    assert decision["version_tag"] is None
    assert decision["project_current_version_tag"] is None
    assert "version_no" not in decision

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == detail["versions"][0]["internal_version_no"]
    rows = await _decisions(version_id)
    assert len(rows) == 1
    assert rows[0].action == "risk_publish"
    assert rows[0].reason == "业务方确认先上线"
    assert rows[0].report_id is not None


async def test_keep_original_version_is_audited_without_promoting(client, monkeypatch):
    project_id, version_id = await _seed_failed_draft(client, monkeypatch)
    before = (await client.get(f"{API}/projects/{project_id}")).json()["project"]["current_version"]

    response = await client.post(
        f"{API}/projects/{project_id}/versions/{version_id}/acceptance/decision",
        json={"action": "keep", "reason": "保留父版本"},
    )
    assert response.status_code == 200, response.text
    after = (await client.get(f"{API}/projects/{project_id}")).json()["project"]["current_version"]
    assert after == before
    rows = await _decisions(version_id)
    assert [row.action for row in rows] == ["keep"]


async def test_decision_rejects_non_failed_version(client, monkeypatch):
    project_id, version_id = await _seed_passed_parent(client, monkeypatch)
    response = await client.post(
        f"{API}/projects/{project_id}/versions/{version_id}/acceptance/decision",
        json={"action": "risk_publish", "confirm": True},
    )
    assert response.status_code == 422
    assert response.json()["details"]["reason"] == "acceptance_decision_not_allowed"


async def test_removing_regression_assertion_requires_confirmation_and_is_audited(
    client, monkeypatch
):
    project_id, parent_id = await _seed_passed_parent(client, monkeypatch)
    _install(monkeypatch, ScriptedRunner())
    payload = {
        "requirement": "调整 2048 计分",
        "outline": OUTLINE_2048,
        "base_version_id": parent_id,
        "change_kind": "revision",
        "revision_note": "调整 2048 计分",
        "generation_mode": "fallback",
        "remove_assertion_ids": ["tiles_initial"],
    }

    blocked = await client.post(f"{API}/projects/{project_id}/changes", json=payload)
    assert blocked.status_code == 409, blocked.text
    error = blocked.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_UNAVAILABLE"
    acceptance = error["details"]["acceptance"]
    assert acceptance["status"] == "unverified"
    assert acceptance["reason"] == "assertion_removal_required"
    assert acceptance["deleted"][0]["id"] == "tiles_initial"
    assert error["details"]["confirmable"] is True

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    draft = detail["versions"][0]
    assert draft["acceptance_status"] == "unverified"
    assert detail["project"]["current_version"] == 1

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={**payload, "confirm_assertion_removal": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["project"]["current_version"] == body["version"]["internal_version_no"]
    reports = await _reports(body["version"]["id"])
    assert reports[0].status == "passed"
    deleted = json.loads(reports[0].deleted_assertions_json)
    assert [item["id"] for item in deleted] == ["tiles_initial"]
    assert deleted[0]["reason"]
    assertion_ids = {item["id"] for item in json.loads(reports[0].assertions_json)}
    assert "tiles_initial" not in assertion_ids


async def test_non_2048_manual_change_is_not_applicable_with_confirmation(client, monkeypatch):
    project_id = await _create_project(client)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    payload = {"requirement": "做一个记账本", "html": HTML_LEDGER, "note": "做一个记账本"}

    blocked = await client.post(f"{API}/projects/{project_id}/changes", json=payload)
    assert blocked.status_code == 409, blocked.text
    error = blocked.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_UNAVAILABLE"
    assert error["details"]["acceptance"]["status"] == "not_applicable"
    assert error["details"]["acceptance"]["failed"] == []
    assert error["details"]["confirmable"] is True

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    draft = detail["versions"][0]
    assert draft["acceptance_status"] == "not_applicable"
    reports = await _reports(draft["id"])
    assert [row.status for row in reports] == ["not_applicable"]
    assert detail["project"]["current_version"] in (None, 0)

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={**payload, "confirm_acceptance": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    body = confirmed.json()
    assert body["version"]["acceptance_status"] == "not_applicable"
    assert "验收通过" not in body["message"]["content"]
    assert all(row.status != "failed" for row in await _reports(body["version"]["id"]))


async def test_artifact_route_retries_once_with_evidence(client, monkeypatch):
    """/artifact 生成路径同样必须“失败证据回注 → 重试一次 → 仍失败才 409”。"""
    project_id = await _create_project(client)
    runner = ScriptedRunner(fail_ids={"tiles_initial"}, calls_fail_times=1)
    _install(monkeypatch, runner)

    response = await client.post(
        f"{API}/projects/{project_id}/artifact",
        json={
            "requirement": "做一个 2048 游戏",
            "plan_summary": "先做计分与棋盘，再补移动与重开。",
            "outline": OUTLINE_2048,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]["acceptance_status"] == "passed"
    reports = await _reports(body["version"]["id"])
    assert [row.status for row in reports] == ["passed", "failed"]
    assert [row.attempt for row in reports] == [2, 1]
    assert reports[0].retry_of_report_id == reports[1].id
    assert runner.calls >= 2


async def test_model_completion_supplies_assertions_when_rules_are_empty(client, monkeypatch):
    project_id = await _create_project(client)
    host.state["assertions_response"] = [
        {
            "id": "counter_text",
            "source_quote": "点击按钮后计数加一",
            "primitive": "text_value",
            "target": "#count",
            "expectation": {"checks": [{"kind": "number", "selector": "#count", "equals": 1}]},
        }
    ]
    _install(monkeypatch, ScriptedRunner())
    outline = {
        "title": "计数器",
        "sections": [{"key": "main", "name": "计数", "blocks": ["当前计数"]}],
        "features": ["点击按钮后计数加一"],
        "interactions": ["点击按钮后计数加一"],
        "seed_data": [],
    }

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "点击按钮后计数加一",
            "outline": outline,
            "revision_note": "点击按钮后计数加一",
        },
    )

    assert response.status_code == 200, response.text
    reports = await _reports(response.json()["version"]["id"])
    assertions = json.loads(reports[0].assertions_json)
    assert [item["id"] for item in assertions] == ["counter_text"]
    assert any(call["stage"] == "assertions" for call in host.state["calls"])


async def test_model_completion_invalid_output_falls_back_to_not_applicable(client, monkeypatch):
    project_id = await _create_project(client)
    host.state["assertions_response"] = [{}] * 6
    _install(monkeypatch, ScriptedRunner())
    outline = {
        "title": "计数器",
        "sections": [{"key": "main", "name": "计数", "blocks": ["当前计数"]}],
        "features": ["点击按钮后计数加一"],
        "interactions": ["点击按钮后计数加一"],
        "seed_data": [],
    }

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "点击按钮后计数加一",
            "outline": outline,
            "revision_note": "点击按钮后计数加一",
        },
    )

    assert response.status_code == 409, response.text
    assert response.json()["details"]["acceptance"]["status"] == "not_applicable"
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    reports = await _reports(detail["versions"][0]["id"])
    assert [row.status for row in reports] == ["not_applicable"]


async def test_missing_contract_selector_fails_with_409_and_keeps_draft(client, monkeypatch):
    """契约声明的选择器缺失时必须直接失败，409 写明缺哪个选择器且不推进版本。"""
    project_id = await _create_project(client)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "0")
    _install(monkeypatch, ScriptedRunner(fail_ids={"selector_sel_tile"}))

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "做一个 2048 游戏",
            "html": HTML_2048_NO_TILES,
            "note": "做一个 2048 游戏",
            "outline": OUTLINE_2048,
        },
    )

    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_FAILED"
    assert ".tile" in error["message"]
    acceptance = error["details"]["acceptance"]
    assert acceptance["status"] == "failed"
    assert acceptance["missing_selectors"] == [".tile"]
    assert "selector_sel_tile" in {item["id"] for item in acceptance["failed"]}

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    draft = detail["versions"][0]
    assert draft["acceptance_status"] == "failed"
    assert detail["project"]["current_version"] in (None, 0)
    reports = await _reports(draft["id"])
    assert [row.status for row in reports] == ["failed"]


def _docker_ready() -> bool:
    try:
        info = subprocess.run(["docker", "info"], capture_output=True, timeout=20)
        if info.returncode != 0:
            return False
        image = os.environ.get("SANDBOX_IMAGE", "nginx:alpine")
        inspect = subprocess.run(
            ["docker", "image", "inspect", image], capture_output=True, timeout=20
        )
        return inspect.returncode == 0
    except Exception:  # noqa: BLE001 - Docker 缺失时跳过真实链路
        return False


def _playwright_ready() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:  # noqa: BLE001 - 浏览器缺失时跳过真实链路
        return False


@pytest.mark.skipif(
    not (_docker_ready() and _playwright_ready()),
    reason="Docker 沙箱镜像或 Playwright/Chromium 不可用，跳过真实链路",
)
async def test_real_docker_preview_and_playwright_full_chain(client, monkeypatch):
    """真实 PG schema + 真实 Docker 沙箱 preview_url + 真实 Playwright 的完整门禁链路。"""
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")

    project_id = await _create_project(client)
    initial = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "做一个 2048 游戏",
            "html": HTML_2048,
            "note": "做一个 2048 游戏",
            "outline": OUTLINE_2048,
        },
    )
    assert initial.status_code == 200, initial.text
    body = initial.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert body["preview_url"] and body["preview_url"].startswith("http://127.0.0.1:")
    parent_id = body["version"]["id"]
    parent_reports = await _reports(parent_id)
    assert parent_reports[0].runner == "playwright"
    assert parent_reports[0].status == "passed"

    revised = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把分数显示改成 100 分",
            "html": HTML_2048_SCORE_100,
            "note": "把分数显示改成 100 分",
            "outline": OUTLINE_2048,
            "base_version_id": parent_id,
        },
    )
    assert revised.status_code == 200, revised.text
    revised_body = revised.json()
    assert revised_body["version"]["acceptance_status"] == "passed"
    assert revised_body["project"]["current_version"] == revised_body["version"]["internal_version_no"]
    revised_reports = await _reports(revised_body["version"]["id"])
    assert revised_reports[0].status == "passed"
    assert revised_reports[0].runner == "playwright"

    # N2：只改分数显示标签、行为退回 0 的手动编辑命中继承断言，降级为
    # unverified（不再只能风险发布）；显式确认一次才推进。
    label_only = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "再把分数显示改成 100 分",
            "html": HTML_2048,
            "note": "再把分数显示改成 100 分",
            "outline": OUTLINE_2048,
            "base_version_id": revised_body["version"]["id"],
        },
    )
    assert label_only.status_code == 409, label_only.text
    error = label_only.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_UNAVAILABLE"
    acceptance_details = error["details"]["acceptance"]
    assert acceptance_details["status"] == "unverified"
    assert acceptance_details["reason"] == "manual_edit_regression_failed"
    assert error["details"]["confirmable"] is True
    failed_ids = {item["id"] for item in acceptance_details["failed"]}
    assert "score_expected" in failed_ids
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == revised_body["version"]["internal_version_no"]
    draft = next(
        item
        for item in detail["versions"]
        if item["acceptance_status"] == "unverified"
        and item["internal_version_no"] == revised_body["version"]["internal_version_no"] + 1
    )
    confirmed = await client.post(
        f"{API}/projects/{project_id}/versions/{draft['id']}/acceptance/confirm",
        json={"confirm": True, "reason": "接受手动编辑的回归"},
    )
    assert confirmed.status_code == 200, confirmed.text
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == draft["internal_version_no"]
