"""Phase 20 集成：失败 → 定向修复 → 复验 → 推进版本 / 非法补丁 409。

AI 边界由测试宿主受控 provider 固定；浏览器边界替换为按 preview HTML 判定的
fake runner，不调用真实模型与真实浏览器。
"""
import json

import pytest
from sqlalchemy import select

from models.acceptance_repair import AcceptanceRepair
from models.acceptance_report import AcceptanceReport
from routers import studio
from schemas.acceptance import AcceptanceResult
from services import acceptance_repair, acceptance_runner
from services.acceptance_runner import RunnerOutcome
from testing import studio_app as host

API = "/api/v1/studio"

OUTLINE_COUNTER = {
    "title": "计数器",
    "sections": [{"key": "counter", "name": "计数器", "blocks": ["当前计数", "加一按钮"]}],
    "features": ["点击按钮后计数加一"],
    "interactions": ["点击按钮后计数加一"],
    "seed_data": [],
}

HTML_COUNTER = """<!DOCTYPE html><html><head><style>
body { font-family: sans-serif; }
</style></head><body>
<!-- atoms:section id=counter -->
<section><p id="count">0</p><button id="add">加一</button></section>
<!-- /atoms:section -->
<script>
document.getElementById('add').addEventListener('click', function () {
  var node = document.getElementById('count');
  node.textContent = String(Number(node.textContent) + 1);
});
</script>
</body></html>"""

INITIAL_ASSERTION = {
    "id": "counter_initial",
    "source_quote": "当前计数为 0",
    "primitive": "initial_state",
    "target": "#count",
    "expectation": {
        "checks": [{"kind": "number", "selector": "#count", "equals": 0}]
    },
}

CLICK_ASSERTION = {
    "id": "counter_after_click",
    "source_quote": "点击按钮后计数加一",
    "primitive": "post_interaction",
    "target": "#add",
    "expectation": {
        "steps": [{"type": "click", "selector": "#add"}, {"type": "wait", "millis": 50}],
        "checks": [{"kind": "number", "selector": "#count", "equals": 1}],
    },
}

HTML_COUNTER_TWO_SCRIPTS = HTML_COUNTER.replace(
    "</body>", "<script>console.log('analytics')</script></body>"
)

SECTION_ASSERTION = {
    "id": "counter_value",
    "source_quote": "当前计数",
    "primitive": "text_value",
    "target": "#count",
    "expectation": {
        "checks": [{"kind": "number", "selector": "#count", "equals": 1}]
    },
}


class HtmlAwareRunner:
    """按 preview URL 对应的 HTML 是否包含修复标记判定通过/失败。"""

    name = "fake"

    def __init__(self, previews, *, failing_id: str, marker: str):
        self.previews = previews
        self.failing_id = failing_id
        self.marker = marker
        self.calls = 0

    def run(self, url, assertions, **_kwargs):
        self.calls += 1
        html = self.previews.get(url, "")
        fixed = self.marker in html
        results = []
        for item in assertions:
            passed = True
            if item.id == self.failing_id:
                passed = fixed
            results.append(
                AcceptanceResult(
                    assertion_id=item.id,
                    primitive=item.primitive,
                    origin=item.origin,
                    passed=passed,
                    selector=item.target or None,
                    expected="fixture-expected",
                    actual="fixture-actual",
                )
            )
        return RunnerOutcome(status="ok", results=results)


@pytest.fixture(autouse=True)
def _restore_runner():
    yield
    acceptance_runner.reset_runner()


def _install(monkeypatch):
    previews = {}

    async def fake_preview(_db, html, _version_id, _user_id):
        url = f"http://127.0.0.1:{9100 + len(previews)}/"
        previews[url] = html
        return url, {"reason": "fake"}

    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    monkeypatch.setenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", "2")
    monkeypatch.setattr(studio, "_try_run_preview", fake_preview)
    host.state["artifact_html"] = HTML_COUNTER
    return previews


def _use_runner(previews, *, failing_id: str, marker: str) -> HtmlAwareRunner:
    runner = HtmlAwareRunner(previews, failing_id=failing_id, marker=marker)
    acceptance_runner.set_runner(runner)
    return runner


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "定向修复", "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _reports(version_id: int) -> list[AcceptanceReport]:
    async with host.sessions() as session:
        rows = await session.execute(
            select(AcceptanceReport)
            .where(AcceptanceReport.version_id == version_id)
            .order_by(AcceptanceReport.id.desc())
        )
        return list(rows.scalars().all())


async def _repairs(version_id: int) -> list[AcceptanceRepair]:
    async with host.sessions() as session:
        rows = await session.execute(
            select(AcceptanceRepair)
            .where(AcceptanceRepair.version_id == version_id)
            .order_by(AcceptanceRepair.id.desc())
        )
        return list(rows.scalars().all())


async def test_directed_script_repair_passes_and_keeps_regression(client, monkeypatch):
    project_id = await _create_project(client)
    previews = _install(monkeypatch)
    host.state["assertions_response"] = [INITIAL_ASSERTION]
    _use_runner(previews, failing_id="counter_after_click", marker="FIXED_SCRIPT")

    parent = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "做一个计数器",
            "outline": OUTLINE_COUNTER,
            "revision_note": "当前计数为 0",
        },
    )
    assert parent.status_code == 200, parent.text
    parent_id = parent.json()["version"]["id"]

    # 修改意见触发新断言；初始产物不满足，修复补丁只改脚本块。
    host.state["assertions_response"] = [CLICK_ASSERTION]
    host.state["repair_response"] = {
        "target": "script",
        "content": HTML_COUNTER.split("<script>", 1)[1]
        .split("</script>", 1)[0]
        + "\n/* FIXED_SCRIPT */\n",
    }
    revised = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "点击按钮后计数加一",
            "outline": OUTLINE_COUNTER,
            "base_version_id": parent_id,
            "change_kind": "revision",
            "revision_note": "点击按钮后计数加一",
            "generation_mode": "fallback",
        },
    )

    assert revised.status_code == 200, revised.text
    body = revised.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert body["project"]["current_version"] == body["version"]["internal_version_no"]
    assert "FIXED_SCRIPT" in body["artifact_html"]

    version_id = body["version"]["id"]
    reports = await _reports(version_id)
    assert [row.status for row in reports] == ["passed", "failed"]
    assert [row.attempt for row in reports] == [2, 1]
    assert reports[0].retry_of_report_id == reports[1].id
    # 父版本已验收断言继续作为回归集执行，且定向修改没有删除它。
    for row in reports:
        results = json.loads(row.results_json)
        regression = [item for item in results if item["assertion_id"] == "counter_initial"]
        assert regression and regression[0]["origin"] == "regression"
        assert regression[0]["passed"] is True

    repairs = await _repairs(version_id)
    assert len(repairs) == 1
    repair = repairs[0]
    assert repair.round == 1
    assert repair.target == acceptance_repair.TARGET_SCRIPT
    assert repair.status == acceptance_repair.STATUS_PASSED
    assert repair.result_report_id == reports[0].id
    plan = json.loads(repair.plan_json)
    assert plan["failed_assertion_ids"] == ["counter_after_click"]
    assert "getElementById" not in json.dumps(plan, ensure_ascii=False)
    assert "<body" not in json.dumps(plan, ensure_ascii=False)

    reports_api = await client.get(
        f"{API}/projects/{project_id}/versions/{version_id}/acceptance"
    )
    assert reports_api.status_code == 200
    payload = reports_api.json()
    assert len(payload["repairs"]) == 1
    assert payload["repairs"][0]["target"] == "script"
    assert payload["repairs"][0]["status"] == "passed"


async def test_directed_style_repair_can_fix_geometry_failure(client, monkeypatch):
    project_id = await _create_project(client)
    previews = _install(monkeypatch)
    host.state["assertions_response"] = [
        {
            "id": "board_inside",
            "source_quote": "棋盘不越界",
            "primitive": "geometry",
            "target": ".board",
            "expectation": {
                "checks": [
                    {
                        "kind": "geometry",
                        "selector": ".board",
                        "container": "body",
                        "relation": "inside",
                    }
                ]
            },
        }
    ]
    host.state["repair_response"] = {
        "target": "style",
        "content": "body { margin: 0; } /* FIXED_STYLE */",
    }
    _use_runner(previews, failing_id="board_inside", marker="FIXED_STYLE")

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "棋盘不越界",
            "outline": OUTLINE_COUNTER,
            "revision_note": "棋盘不越界",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert "FIXED_STYLE" in body["artifact_html"]
    repairs = await _repairs(body["version"]["id"])
    assert [item.target for item in repairs] == [acceptance_repair.TARGET_STYLE]
    assert repairs[0].status == acceptance_repair.STATUS_PASSED


async def test_directed_section_repair_changes_only_target_section(client, monkeypatch):
    project_id = await _create_project(client)
    previews = _install(monkeypatch)
    host.state["assertions_response"] = [SECTION_ASSERTION]
    host.state["repair_mode"] = "section_fix"
    host.state["repair_section_content"] = (
        '<section><p id="count">1</p><button id="add">加一</button>'
        "<!-- FIXED_SECTION --></section>"
    )
    _use_runner(previews, failing_id="counter_value", marker="FIXED_SECTION")

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把当前计数改成一",
            "outline": OUTLINE_COUNTER,
            "revision_note": "把当前计数改成一",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert "FIXED_SECTION" in body["artifact_html"]
    # 目标区块之外的样式与脚本必须逐字保留。
    assert "body { font-family: sans-serif; }" in body["artifact_html"]
    assert "addEventListener('click'" in body["artifact_html"]
    repairs = await _repairs(body["version"]["id"])
    assert [item.target for item in repairs] == [acceptance_repair.TARGET_SECTION]
    assert repairs[0].status == acceptance_repair.STATUS_PASSED
    assert json.loads(repairs[0].plan_json)["section_key"] == "counter"


async def test_directed_script_repair_disambiguates_multiple_blocks(client, monkeypatch):
    project_id = await _create_project(client)
    previews = _install(monkeypatch)
    host.state["artifact_html"] = HTML_COUNTER_TWO_SCRIPTS
    host.state["assertions_response"] = [CLICK_ASSERTION]
    host.state["repair_response"] = {
        "target": "script",
        "content": "document.getElementById('add').addEventListener('click', function () {"
        " document.getElementById('count').textContent = '1'; });/* FIXED_SCRIPT */",
    }
    _use_runner(previews, failing_id="counter_after_click", marker="FIXED_SCRIPT")

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "点击按钮后计数加一",
            "outline": OUTLINE_COUNTER,
            "revision_note": "点击按钮后计数加一",
        },
    )

    assert response.status_code == 200, response.text
    artifact = response.json()["artifact_html"]
    assert "FIXED_SCRIPT" in artifact
    assert "console.log('analytics')" in artifact
    repairs = await _repairs(response.json()["version"]["id"])
    assert repairs[0].target == acceptance_repair.TARGET_SCRIPT
    assert json.loads(repairs[0].plan_json)["block_index"] == 0


async def test_invalid_patch_falls_back_and_never_publishes(client, monkeypatch):
    project_id = await _create_project(client)
    previews = _install(monkeypatch)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "0")
    host.state["assertions_response"] = [CLICK_ASSERTION]
    host.state["repair_mode"] = "invalid"
    _use_runner(previews, failing_id="counter_after_click", marker="FIXED_SCRIPT")

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "点击按钮后计数加一",
            "outline": OUTLINE_COUNTER,
            "revision_note": "点击按钮后计数加一",
        },
    )

    assert response.status_code == 409, response.text
    error = response.json()
    assert error["code"] == "STUDIO_ACCEPTANCE_FAILED"

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] in (None, 0)
    version_id = detail["versions"][0]["id"]
    assert detail["versions"][0]["acceptance_status"] == "failed"

    reports = await _reports(version_id)
    assert [row.status for row in reports] == ["failed"]
    repairs = await _repairs(version_id)
    assert len(repairs) == 1
    assert repairs[0].status == acceptance_repair.STATUS_INVALID_PATCH
    assert repairs[0].result_report_id is None
    assert "patch" in (repairs[0].reason or "")
    artifact = await client.get(f"{API}/versions/{version_id}")
    assert artifact.status_code == 200
    assert "FIXED_SCRIPT" not in artifact.json()["artifact_html"]


async def test_repair_rounds_stop_at_two_and_keep_draft(client, monkeypatch):
    project_id = await _create_project(client)
    previews = _install(monkeypatch)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "0")
    host.state["assertions_response"] = [CLICK_ASSERTION]
    host.state["repair_responses"] = [
        {"target": "script", "content": "/* ROUND1 */"},
        {"target": "script", "content": "/* ROUND2 */"},
        {"target": "script", "content": "/* ROUND3 */"},
    ]
    _use_runner(previews, failing_id="counter_after_click", marker="NEVER_PASS")

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "点击按钮后计数加一",
            "outline": OUTLINE_COUNTER,
            "revision_note": "点击按钮后计数加一",
        },
    )

    assert response.status_code == 409, response.text
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] in (None, 0)
    version_id = detail["versions"][0]["id"]
    assert detail["versions"][0]["acceptance_status"] == "failed"

    reports = await _reports(version_id)
    assert [row.attempt for row in reports] == [3, 2, 1]
    assert all(row.status == "failed" for row in reports)
    repairs = await _repairs(version_id)
    assert [row.round for row in repairs] == [2, 1]
    assert all(row.status == acceptance_repair.STATUS_FAILED for row in repairs)
    assert all(row.result_report_id is not None for row in repairs)
    patch_calls = [call for call in host.state["calls"] if call["stage"] == "repair_patch"]
    assert len(patch_calls) == 2
    artifact = (await client.get(f"{API}/versions/{version_id}")).json()["artifact_html"]
    assert "ROUND2" in artifact and "ROUND3" not in artifact
