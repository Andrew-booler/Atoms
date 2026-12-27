"""Phase 20 第二批：真实 Playwright + 静态 2048 类页面 fixture。

覆盖“几何断言失败 → 样式定向修复 → 复验通过 → 回归断言仍通过”，以及
“越界补丁 → 409 且不发布”。AI 边界仍由受控 provider 固定，不调用真实模型；
浏览器使用本机静态 HTTP 服务 + 真实 Playwright，不依赖 Docker。
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
from sqlalchemy import select

from models.acceptance_repair import AcceptanceRepair
from models.acceptance_report import AcceptanceReport
from routers import studio
from services import acceptance_repair, acceptance_runner
from testing import studio_app as host

API = "/api/v1/studio"

OUTLINE_LAYOUT = {
    "title": "页面布局",
    "sections": [{"key": "layout", "name": "布局", "blocks": ["展示现有元素"]}],
    "features": [],
    "interactions": [],
    "seed_data": [],
}

HTML_TILES_OUTSIDE = """<!DOCTYPE html><html><head><style>
body { margin: 0; font-family: sans-serif; }
.board { position: relative; width: 320px; height: 320px; border: 1px solid #333; }
.tile { position: absolute; width: 80px; height: 80px; background: #ccc; }
</style></head><body>
<!-- atoms:section id=board -->
<section><div class="board" id="board">
  <div class="tile" id="t0" style="left: 420px; top: 0">2</div>
  <div class="tile" id="t1" style="left: 500px; top: 0">2</div>
</div></section>
<!-- /atoms:section -->
<script>function noop() {}</script>
</body></html>"""

COUNT_ASSERTION = {
    "id": "tiles_count",
    "source_quote": "现有元素",
    "primitive": "initial_state",
    "target": ".tile",
    "expectation": {
        "checks": [{"kind": "count", "selector": ".tile", "equals": 2}]
    },
}

GEOMETRY_ASSERTION = {
    "id": "tiles_inside_board",
    "source_quote": "修复页面布局",
    "primitive": "geometry",
    "target": ".tile",
    "expectation": {
        "checks": [
            {
                "kind": "geometry",
                "selector": ".tile",
                "container": ".board",
                "relation": "inside",
            }
        ]
    },
}


def _playwright_ready() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:  # noqa: BLE001 - 依赖或浏览器缺失时跳过
        return False


pytestmark = pytest.mark.skipif(
    not _playwright_ready(), reason="Playwright/Chromium 未安装，跳过真实浏览器 fixture"
)


class _PreviewHandler(BaseHTTPRequestHandler):
    versions: dict = {}

    def do_GET(self):  # noqa: N802 - http.server 约定
        parsed = urlparse(self.path)
        raw = parsed.path.rstrip("/").split("/")[-1]
        try:
            version_id = int(raw)
        except ValueError:
            version_id = -1
        body = (self.versions.get(version_id) or "<!DOCTYPE html><html><body></body></html>").encode(
            "utf-8"
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        return


@pytest.fixture
def preview_server(monkeypatch):
    _PreviewHandler.versions = {}
    server = ThreadingHTTPServer(("127.0.0.1", 0), _PreviewHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]

    async def fake_preview(_db, html, version_id, _user_id):
        _PreviewHandler.versions[version_id] = html
        return f"http://127.0.0.1:{port}/v/{version_id}", {"reason": "static_fixture"}

    monkeypatch.setattr(studio, "_try_run_preview", fake_preview)
    monkeypatch.setenv("STUDIO_ACCEPTANCE_MODE", "enforce")
    monkeypatch.setenv("STUDIO_ACCEPTANCE_REPAIR_ROUNDS", "2")
    monkeypatch.setenv("STUDIO_ACCEPTANCE_RETRY_LIMIT", "0")
    acceptance_runner.reset_runner()
    try:
        yield
    finally:
        acceptance_runner.reset_runner()
        server.shutdown()
        server.server_close()


async def _create_project(client) -> int:
    response = await client.post(f"{API}/projects", json={"name": "2048 修复", "description": ""})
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
            .order_by(AcceptanceRepair.round.asc())
        )
        return list(rows.scalars().all())


async def test_real_playwright_style_repair_passes_and_keeps_regression(client, preview_server):
    project_id = await _create_project(client)
    host.state["artifact_html"] = HTML_TILES_OUTSIDE
    host.state["assertions_responses"] = [
        [COUNT_ASSERTION],
        [COUNT_ASSERTION, GEOMETRY_ASSERTION],
    ]
    host.state["repair_mode"] = "style_fix"

    parent = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "展示现有元素",
            "outline": OUTLINE_LAYOUT,
            "revision_note": "展示现有元素",
        },
    )
    assert parent.status_code == 200, parent.text
    parent_id = parent.json()["version"]["id"]
    parent_reports = await _reports(parent_id)
    assert parent_reports[0].status == "passed"
    assert parent_reports[0].runner == "playwright"

    revised = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "修复页面布局，保持现有元素",
            "outline": OUTLINE_LAYOUT,
            "base_version_id": parent_id,
            "change_kind": "revision",
            "revision_note": "修复页面布局，保持现有元素",
            "generation_mode": "fallback",
        },
    )

    assert revised.status_code == 200, revised.text
    body = revised.json()
    assert body["version"]["acceptance_status"] == "passed"
    assert body["project"]["current_version"] == body["version"]["internal_version_no"]
    assert "!important" in body["artifact_html"]
    assert "function noop" in body["artifact_html"]

    reports = await _reports(body["version"]["id"])
    assert [row.status for row in reports] == ["passed", "failed"]
    assert [row.attempt for row in reports] == [2, 1]
    assert all(row.runner == "playwright" for row in reports)

    failed_results = {item["assertion_id"]: item for item in json.loads(reports[1].results_json)}
    passed_results = {item["assertion_id"]: item for item in json.loads(reports[0].results_json)}
    assert failed_results["tiles_count"]["origin"] == "regression"
    assert failed_results["tiles_count"]["passed"] is True
    assert failed_results["tiles_inside_board"]["passed"] is False
    assert passed_results["tiles_count"]["origin"] == "regression"
    assert passed_results["tiles_count"]["passed"] is True
    assert passed_results["tiles_inside_board"]["passed"] is True

    repairs = await _repairs(body["version"]["id"])
    assert len(repairs) == 1
    assert repairs[0].target == acceptance_repair.TARGET_STYLE
    assert repairs[0].status == acceptance_repair.STATUS_PASSED
    plan = json.loads(repairs[0].plan_json)
    assert plan["failed_assertion_ids"] == ["tiles_inside_board"]
    assert plan["block_index"] == 0


async def test_real_playwright_breakout_patch_returns_409_and_never_publishes(client, preview_server):
    project_id = await _create_project(client)
    host.state["artifact_html"] = HTML_TILES_OUTSIDE
    host.state["assertions_responses"] = [
        [COUNT_ASSERTION],
        [COUNT_ASSERTION, GEOMETRY_ASSERTION],
    ]
    host.state["repair_mode"] = "breakout"

    parent = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "展示现有元素",
            "outline": OUTLINE_LAYOUT,
            "revision_note": "展示现有元素",
        },
    )
    assert parent.status_code == 200, parent.text
    parent_id = parent.json()["version"]["id"]

    revised = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "修复页面布局，保持现有元素",
            "outline": OUTLINE_LAYOUT,
            "base_version_id": parent_id,
            "change_kind": "revision",
            "revision_note": "修复页面布局，保持现有元素",
            "generation_mode": "fallback",
        },
    )

    assert revised.status_code == 409, revised.text
    assert revised.json()["code"] == "STUDIO_ACCEPTANCE_FAILED"
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] != detail["versions"][0]["internal_version_no"]
    version_id = detail["versions"][0]["id"]
    assert detail["versions"][0]["acceptance_status"] == "failed"

    repairs = await _repairs(version_id)
    assert len(repairs) == 1
    assert repairs[0].status == acceptance_repair.STATUS_INVALID_PATCH
    assert repairs[0].result_report_id is None
    artifact = (await client.get(f"{API}/versions/{version_id}")).json()["artifact_html"]
    assert "<div>breakout</div>" not in artifact
    assert artifact == HTML_TILES_OUTSIDE
