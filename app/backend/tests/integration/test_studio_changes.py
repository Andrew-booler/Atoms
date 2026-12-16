"""Phase 18 批次 2：统一 /changes 入口与 Iteration 同事务落库集成测试。

AI 边界仍由测试宿主的受控提供者返回固定结果；不调用真实模型。
"""
import json

from sqlalchemy import func, select

from models.studio_iterations import StudioIteration
from models.studio_versions import Studio_versions
from routers.studio import _plan_request_text
from services import studio_output
from testing import studio_app as host

API = "/api/v1/studio"
HTML = "<!DOCTYPE html><html><head><title>改</title></head><body><h1>手改</h1></body></html>"


def _fixture(requirement: str):
    return studio_output.fixture(requirement)


async def _create_project(client, name: str = "变更入口") -> int:
    response = await client.post(f"{API}/projects", json={"name": name, "description": ""})
    assert response.status_code == 201
    return response.json()["id"]


async def _count_iterations(project_id: int) -> int:
    async with host.engine.connect() as conn:
        return await conn.scalar(
            select(func.count())
            .select_from(StudioIteration)
            .where(StudioIteration.project_id == project_id)
        )


async def test_changes_initial_creates_iteration_and_version_link(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    iteration_id = body["iteration_id"]
    assert isinstance(iteration_id, int)

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, iteration_id)
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.project_id == project_id
    assert iteration.change_kind == "initial"
    assert iteration.generation_mode == "full"
    assert iteration.iteration_no == 1
    assert iteration.result_version_id == version.id
    assert iteration.plan_payload()["summary"]
    assert iteration.outline_payload()["title"] == fixture["outline"]["title"]
    assert version.iteration_id == iteration.id
    assert version.change_kind == "initial"
    assert version.generation_mode == "full"
    assert version.outline_json
    manifest = iteration.context_manifest_dict()
    assert manifest is not None
    assert manifest["requirement_included"] is True
    layers = {layer["layer"]: layer for layer in manifest["layers"]}
    assert set(layers) == {"L0", "L1", "L2", "L3"}
    assert layers["L0"]["included"] is True
    assert layers["L0"]["estimated_tokens"] > 0
    assert manifest["total_estimated_tokens"] <= manifest["stage_budget"]
    assert body["message"]["meta"]["iteration_id"] == iteration.id
    assert await _count_iterations(project_id) == 1


async def test_changes_revision_persists_revision_note_and_parent(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    note = "把标题改成红色"
    second = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": note,
            "plan_summary": "",
            "outline": fixture["outline"],
            "base_version_id": base_version_id,
            "revision_note": note,
        },
    )
    # Outline 与父版本一致时无法做分节替换：409 且不写与父版本相同的新版本。
    assert second.status_code == 409
    pending = second.json()["details"]["pending"]
    assert pending["reason"] == "section_patch_no_change:no_affected_sections"
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert len(detail["versions"]) == 1

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": note,
            "plan_summary": "",
            "outline": fixture["outline"],
            "base_version_id": base_version_id,
            "revision_note": note,
            "generation_mode": "fallback",
        },
    )
    assert confirmed.status_code == 200
    body = confirmed.json()

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.change_kind == "revision"
    assert iteration.revision_note == note
    assert iteration.parent_version_id == base_version_id
    assert version.revision_note == note
    assert version.parent_version_id == base_version_id
    assert version.change_kind == "revision"


async def test_changes_manual_html_creates_manual_edit_iteration(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "手动编辑源码",
            "html": HTML,
            "note": "加了标题",
            "base_version_id": base_version_id,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["artifact_html"] == HTML

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.change_kind == "manual_edit"
    assert iteration.revision_note == "加了标题"
    assert iteration.result_version_id == version.id
    assert version.change_kind == "manual_edit"
    assert version.revision_note == "加了标题"
    assert "加了标题" in version.label


async def test_plan_precreates_iteration_and_changes_reuses_it(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)

    planned = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": requirement}
    )
    assert planned.status_code == 200
    plan_body = planned.json()
    iteration_id = plan_body["iteration_id"]
    assert isinstance(iteration_id, int)
    async with host.sessions() as session:
        plan_iteration = await session.get(StudioIteration, iteration_id)
    assert plan_iteration.context_manifest_dict()["stage"] == "plan"

    outlined = await client.post(
        f"{API}/projects/{project_id}/outline",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(plan_body["plan"]),
            "iteration_id": iteration_id,
        },
    )
    assert outlined.status_code == 200
    assert outlined.json()["iteration_id"] == iteration_id
    async with host.sessions() as session:
        outline_iteration = await session.get(StudioIteration, iteration_id)
    assert outline_iteration.context_manifest_dict()["stage"] == "outline"

    changed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(plan_body["plan"]),
            "outline": fixture["outline"],
            "iteration_id": iteration_id,
        },
    )
    assert changed.status_code == 200
    assert changed.json()["iteration_id"] == iteration_id
    assert await _count_iterations(project_id) == 1

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, iteration_id)
    assert iteration is not None
    assert iteration.result_version_id == changed.json()["version"]["id"]
    assert iteration.context_manifest_dict()["stage"] == "artifact"


async def test_legacy_artifact_returns_iteration_id(client):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)

    response = await client.post(
        f"{API}/projects/{project_id}/artifact",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert isinstance(body["iteration_id"], int)

    async with host.sessions() as session:
        version = await session.get(Studio_versions, body["version"]["id"])
    assert version is not None
    assert version.iteration_id == body["iteration_id"]
    assert version.change_kind == "initial"
    assert version.generation_mode == "full"


async def _seed_revision_base(client, html: str, outline: dict):
    fixture = _fixture("记录每日饮水")
    project_id = await _create_project(client)
    initial = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "记录每日饮水",
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert initial.status_code == 200
    base_id = initial.json()["version"]["id"]
    async with host.sessions() as session:
        version = await session.get(Studio_versions, base_id)
        version.artifact_html = html
        version.outline_json = json.dumps(outline, ensure_ascii=False)
        # 覆盖 Outline 后必须同步清空旧快照，否则功能契约会继续读取种子版本的数据。
        version.feature_snapshot = None
        await session.commit()
    return project_id, base_id


def _marked_html(*items: tuple[str, str]) -> str:
    body = "\n".join(
        f"<!-- atoms:section id={key} -->\n<section>{inner}</section>\n<!-- /atoms:section -->"
        for key, inner in items
    )
    return f"<!DOCTYPE html><html><head></head><body><main>{body}</main></body></html>"


async def test_revision_section_patch_preserves_unaffected_sections(client):
    parent_outline = {
        "title": "饮水",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "footer", "name": "页脚", "blocks": []},
        ],
        "interactions": [],
        "seed_data": [],
    }
    current_outline = json.loads(json.dumps(parent_outline))
    current_outline["sections"][0]["name"] = "新首页"
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把首页标题改大",
            "plan_summary": "修改首页",
            "outline": current_outline,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "把首页标题改大",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["generation_mode"] == "section_patch"
    assert "新首页" in body["artifact_html"]
    assert "<!-- atoms:section id=footer -->\n<section><p>页脚</p></section>\n<!-- /atoms:section -->" in body["artifact_html"]
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    assert iteration.generation_mode == "section_patch"


async def test_revision_lazily_injects_markers_for_legacy_html(client):
    parent_outline = {
        "title": "饮水",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "footer", "name": "页脚", "blocks": []},
        ],
        "interactions": [],
        "seed_data": [],
    }
    current_outline = json.loads(json.dumps(parent_outline))
    current_outline["sections"][0]["name"] = "新首页"
    legacy = (
        "<!DOCTYPE html><html><body><main>"
        '<section id="hero"><h1>旧</h1></section>'
        '<section id="footer"><p>页脚</p></section>'
        "</main></body></html>"
    )
    project_id, base_id = await _seed_revision_base(client, legacy, parent_outline)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把首页标题改大",
            "outline": current_outline,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "把首页标题改大",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["generation_mode"] == "section_patch"
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    manifest = iteration.context_manifest_dict()
    assert manifest["marker_adapter"] == "lazy_injection"
    assert "<p>页脚</p>" in body["artifact_html"]


async def test_revision_remove_only_is_deterministic_and_invalid_patch_needs_confirmation(client):
    parent_outline = {
        "title": "饮水",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "list", "name": "列表", "blocks": []},
            {"key": "footer", "name": "页脚", "blocks": []},
        ],
        "interactions": [],
        "seed_data": [],
    }
    removed_outline = json.loads(json.dumps(parent_outline))
    removed_outline["sections"] = [
        section for section in removed_outline["sections"] if section["key"] != "list"
    ]
    html = _marked_html(
        ("hero", "<h1>首页</h1>"), ("list", "<ul></ul>"), ("footer", "<p>页脚</p>")
    )
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "删除列表",
            "outline": removed_outline,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "删除列表",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["generation_mode"] == "section_patch"
    assert "atoms:section id=list" not in body["artifact_html"]
    assert "atoms:section id=footer" in body["artifact_html"]
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    assert iteration.context_manifest_dict()["deterministic_removal"] is True

    # 分节替换连续失败：自动带完整旧页重试一次，仍失败则要求用户确认整页重做。
    host.state["patch_mode"] = "invalid_section"
    calls_before = len(host.state["calls"])
    try:
        current = json.loads(json.dumps(parent_outline))
        current["sections"][0]["name"] = "新首页"
        blocked = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "把首页标题改大",
                "outline": current,
                "base_version_id": base_id,
                "change_kind": "revision",
                "revision_note": "把首页标题改大",
            },
        )
    finally:
        host.state["patch_mode"] = ""
    assert blocked.status_code == 409
    error = blocked.json()
    assert error["code"] == "STUDIO_CHANGE_NEEDS_CONFIRMATION"
    assert error["details"]["pending"]["type"] == "full_rebuild"
    assert error["details"]["pending"]["reason"].startswith("section_patch_failed:")
    # 两次分节尝试：第二次带完整旧页；未发生整页重做，也未写新版本。
    blocked_calls = host.state["calls"][calls_before:]
    section_calls = [row for row in blocked_calls if row["stage"] == "section_patch"]
    assert len(section_calls) == 2
    assert section_calls[0]["kwargs"].get("parent_html") is None
    assert "<p>页脚</p>" in section_calls[1]["kwargs"]["parent_html"]
    assert not [row for row in blocked_calls if row["stage"] == "artifact"]
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 2
    assert len(detail["versions"]) == 2
    async with host.sessions() as session:
        pending_iteration = await session.get(StudioIteration, error["details"]["iteration_id"])
    assert pending_iteration.result_version_id is None
    assert pending_iteration.context_manifest_dict()["pending_confirmation"]["type"] == "full_rebuild"

    # 用户确认整页重做后，带 generation_mode=fallback 重发才发布；父页面进入提示词。
    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把首页标题改大",
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "把首页标题改大",
            "generation_mode": "fallback",
        },
    )
    assert confirmed.status_code == 200
    confirmed_body = confirmed.json()
    assert confirmed_body["generation_mode"] == "fallback"
    assert confirmed_body["fallback_reason"] == "requested_fallback"
    artifact_calls = [row for row in host.state["calls"] if row["stage"] == "artifact"]
    assert artifact_calls
    artifact_kwargs = artifact_calls[-1]["kwargs"]
    assert "<p>页脚</p>" in artifact_kwargs["context"]
    assert "atoms:section id=footer" in artifact_kwargs["change_context"]


async def test_revision_remove_with_dangling_reference_needs_confirmation(client):
    parent_outline = {
        "title": "饮水",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "stats", "name": "统计", "blocks": []},
        ],
        "interactions": [],
        "seed_data": [],
    }
    removed_outline = json.loads(json.dumps(parent_outline))
    removed_outline["sections"] = [removed_outline["sections"][0]]
    html = _marked_html(
        ("hero", '<a href="#stats-panel">统计</a>'),
        ("stats", "<div id=stats-panel>统计</div>"),
    )
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "删除统计",
            "outline": removed_outline,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "删除统计",
        },
    )
    # 确定性删除会留下悬空引用：不再静默整页重做，改由用户确认。
    assert response.status_code == 409
    pending = response.json()["details"]["pending"]
    assert pending["type"] == "full_rebuild"
    assert pending["reason"].startswith("section_patch_failed:dangling_references:")

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "删除统计",
            "outline": removed_outline,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "删除统计",
            "generation_mode": "fallback",
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["generation_mode"] == "fallback"


async def test_changes_rejects_cross_user_base_version(client, other_headers):
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client)
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    async with host.sessions() as session:
        foreign = Studio_versions(
            user_id=host.OTHER_USER_ID,
            project_id=project_id,
            version_no=99,
            label="v99",
            artifact_html="<html><body>other</body></html>",
        )
        session.add(foreign)
        await session.commit()
        foreign_id = foreign.id

    denied = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "越权基线",
            "outline": fixture["outline"],
            "base_version_id": foreign_id,
        },
    )
    assert denied.status_code == 404
    # 自己的基线仍可正常使用，说明上面的 404 不是误判。
    allowed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "outline": fixture["outline"],
            "base_version_id": base_version_id,
        },
    )
    assert allowed.status_code == 200


def _feature_outline(*section_names: str, features=None) -> dict:
    return {
        "title": "饮水",
        "sections": [{"name": name, "blocks": []} for name in section_names],
        "features": list(features or []),
        "interactions": [],
        "seed_data": [],
    }


async def test_changes_persist_feature_snapshot_for_initial(client):
    outline = _feature_outline("首页", "今日记录", features=["记录饮水量", "撤销最后一杯"])
    project_id = await _create_project(client)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={"requirement": "记录每日饮水", "plan_summary": "做个追踪器", "outline": outline},
    )
    assert response.status_code == 200
    body = response.json()

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    snapshot = json.loads(version.feature_snapshot)
    labels = [item["label"] for item in snapshot["features"]]
    assert snapshot["source"] == "outline.features"
    assert "记录饮水量" in labels and "今日记录" in labels
    record = iteration.feature_snapshot_payload()
    assert record["snapshot"]["features"] == snapshot["features"]
    assert record["coverage"] is None
    assert "feature_contract" not in (iteration.context_manifest_dict() or {})


async def test_feature_silent_removal_blocks_publish_until_confirmed(client):
    parent_outline = _feature_outline("首页", "今日记录", features=["记录饮水量"])
    html = _marked_html(("首页", "<h1>首页</h1>"), ("今日记录", "<ul></ul>"))
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)
    current = _feature_outline("首页", features=["记录饮水量"])

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "新增夜间模式",
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "feature",
        },
    )
    # 未解释的移除不再只追加警告：先返回 409，等待用户确认。
    assert response.status_code == 409
    error = response.json()
    assert error["code"] == "STUDIO_CHANGE_NEEDS_CONFIRMATION"
    pending = error["details"]["pending"]
    assert pending["type"] == "feature_removal"
    assert "今日记录" in pending["removed"]

    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert len(detail["versions"]) == 1
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, error["details"]["iteration_id"])
    contract = iteration.context_manifest_dict()["feature_contract"]
    assert contract["action"] == "flagged"
    assert contract["confirmation"]["decision"] == "not_intended"
    assert [item["label"] for item in contract["unexplained_removals"]] == ["今日记录"]

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "新增夜间模式",
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "feature",
            "confirm_feature_removal": True,
        },
    )
    assert confirmed.status_code == 200
    body = confirmed.json()
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    contract = iteration.context_manifest_dict()["feature_contract"]
    assert contract["user_confirmed"] is True
    assert "未在需求中明确说明" not in body["message"]["content"]
    snapshot = json.loads(version.feature_snapshot)
    assert [item["label"] for item in snapshot["features"]] == ["记录饮水量", "首页"]
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 2


async def test_feature_explicit_removal_is_explained_without_confirmation(client):
    parent_outline = _feature_outline("首页", "导出", features=["导出报表"])
    html = _marked_html(("首页", "<h1>首页</h1>"), ("导出", "<button>导出</button>"))
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)
    current = _feature_outline("首页", features=["记录饮水量"])

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "删除导出报表功能，改为记录饮水量",
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "feature",
        },
    )
    assert response.status_code == 200
    body = response.json()

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    contract = iteration.context_manifest_dict()["feature_contract"]
    assert contract["action"] == "pass"
    assert contract["confirmation"] is None
    reasons = {
        item["label"]: item["reason"] for item in contract["explained_removals"]
    }
    assert reasons["导出报表"] == "requirement_explicit"
    assert reasons["导出"] == "requirement_explicit"
    assert "未在需求中明确说明" not in body["message"]["content"]


PARENT_2048_HTML = """<!DOCTYPE html><html><head><style>:root { --tile: 72px; }</style></head><body>
<!-- atoms:section id=score -->
<section><h1>2048</h1><p>分数 <span id="score">0</span></p><p>最高 <span id="best">0</span></p>
<script>const BEST_KEY = 'best2048'; let score = 0; let best = loadBest(); function loadBest(){ return 0; }</script></section>
<!-- /atoms:section -->
<!-- atoms:section id=board -->
<section><div class="board"><script>const SIZE = 4;</script></div></section>
<!-- /atoms:section -->
<!-- atoms:section id=tiles -->
<section><div class="tile" style="left:0;top:0">2</div><script>function spawnTile(){}</script></section>
<!-- /atoms:section -->
<!-- atoms:section id=controls -->
<section><button id="restart">重新开始</button></section>
<!-- /atoms:section -->
</body></html>"""

PARENT_2048_OUTLINE = {
    "title": "2048",
    "sections": [
        {"key": "score", "name": "计分", "blocks": ["当前分数", "最高分"]},
        {"key": "board", "name": "棋盘", "blocks": ["4×4 棋盘"]},
        {"key": "tiles", "name": "棋子动画", "blocks": ["生成动画"]},
        {"key": "controls", "name": "控制", "blocks": ["重新开始"]},
    ],
    "features": [
        "4×4 棋盘",
        "分数与最高分 localStorage 持久化",
        "棋子生成动画",
        "重新开始按钮",
    ],
    "interactions": ["方向键移动并合成", "完全无法移动时游戏结束"],
    "seed_data": [],
}


async def test_2048_revision_keeps_old_features_and_only_touches_target_section(client):
    """2048 回归：内容类修改只替换目标区块，不得变成 8×8、不得丢 localStorage 与重开按钮。"""
    current = json.loads(json.dumps(PARENT_2048_OUTLINE))
    current["sections"][2]["blocks"] = [
        "新生成的棋子高亮显示",
        "棋子生成后停留在对应格子",
    ]
    project_id, base_id = await _seed_revision_base(
        client, PARENT_2048_HTML, PARENT_2048_OUTLINE
    )

    note = "棋子在对应格子里出现，并标记最新生成的棋子"
    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": note,
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": note,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    html = body["artifact_html"]
    assert body["generation_mode"] == "section_patch"

    # 旧功能与页面结构保留。
    assert "const SIZE = 4;" in html
    assert "best2048" in html
    assert "loadBest" in html
    assert '<span id="score">0</span>' in html
    assert "重新开始" in html
    # 新页面结构清单不得覆盖父契约。
    assert "8×8" not in html
    assert "动画调试开关" not in html
    assert "1240" not in html
    assert "5600" not in html
    # 只改目标区块：其他区块保持父产物原文。
    assert '<script>const SIZE = 4;</script>' in html
    assert '<button id="restart">重新开始</button>' in html
    assert "新生成的棋子高亮显示" in html

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    manifest = iteration.context_manifest_dict()
    assert manifest["feature_contract"]["action"] == "pass"
    section_calls = [row for row in host.state["calls"] if row["stage"] == "section_patch"]
    assert len(section_calls) == 1
    context_text = section_calls[0]["kwargs"]["change_context"]
    # 父版本功能清单作为「必须保留」的合同进入常驻上下文。
    assert "必须保留的旧功能" in context_text
    assert "重新开始按钮" in context_text


async def test_revision_section_patch_retries_with_full_parent_page(client):
    """分节失败自动带完整旧页重试一次；重试成功仍只替换目标区块。"""
    parent_outline = {
        "title": "饮水",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "footer", "name": "页脚", "blocks": []},
        ],
        "interactions": [],
        "seed_data": [],
    }
    current = json.loads(json.dumps(parent_outline))
    current["sections"][0]["name"] = "新首页"
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)

    host.state["patch_mode"] = "invalid_section_once"
    calls_before = len(host.state["calls"])
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "把首页标题改大",
                "outline": current,
                "base_version_id": base_id,
                "change_kind": "revision",
                "revision_note": "把首页标题改大",
            },
        )
    finally:
        host.state["patch_mode"] = ""

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["generation_mode"] == "section_patch"
    assert "新首页" in body["artifact_html"]
    assert "<p>页脚</p>" in body["artifact_html"]
    new_calls = host.state["calls"][calls_before:]
    section_calls = [row for row in new_calls if row["stage"] == "section_patch"]
    assert len(section_calls) == 2
    assert section_calls[0]["kwargs"].get("parent_html") is None
    assert section_calls[1]["kwargs"]["parent_html"].count("atoms:section id=") >= 2
    # 重试成功不得升级为整页重做。
    assert not [row for row in new_calls if row["stage"] == "artifact"]
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    assert iteration.context_manifest_dict()["section_patch_attempts"] == 2


async def test_outline_revision_patch_failure_asks_confirmation_and_merges_parent_features(
    client,
):
    """Outline 增量补丁失败不静默全量；用户确认后整页重做并并入父功能。"""
    parent_outline = {
        "title": "2048",
        "sections": [{"key": "board", "name": "棋盘", "blocks": []}],
        "features": ["重新开始按钮"],
        "interactions": [],
        "seed_data": [],
    }
    project_id, base_id = await _seed_revision_base(
        client, _marked_html(("board", "<div>棋盘</div>")), parent_outline
    )

    host.state["patch_mode"] = "invalid_outline"
    try:
        blocked = await client.post(
            f"{API}/projects/{project_id}/outline",
            json={
                "requirement": "修复棋子生成动画",
                "base_version_id": base_id,
                "change_kind": "revision",
            },
        )
    finally:
        host.state["patch_mode"] = ""
    assert blocked.status_code == 409
    pending = blocked.json()["details"]["pending"]
    assert pending["type"] == "full_rebuild"
    assert pending["reason"].startswith("outline_patch_failed:")

    # 未确认前不产生全量 Outline。
    assert not [row for row in host.state["calls"] if row["stage"] == "outline"]

    rebuilt = await client.post(
        f"{API}/projects/{project_id}/outline",
        json={
            "requirement": "修复棋子生成动画",
            "base_version_id": base_id,
            "change_kind": "revision",
            "allow_full_rebuild": True,
        },
    )
    assert rebuilt.status_code == 200, rebuilt.text
    data = rebuilt.json()
    assert data["generation_mode"] == "fallback"
    labels = data["outline"]["features"]
    assert "棋盘" in labels
    assert "重新开始按钮" in labels
    patch_calls = [row for row in host.state["calls"] if row["stage"] == "outline_patch"]
    assert len(patch_calls) == 2
    outline_calls = [row for row in host.state["calls"] if row["stage"] == "outline"]
    assert len(outline_calls) == 1
    # 全量重建的提示词里同样带着「必须保留」的父版本契约。
    rebuild_context = outline_calls[0]["kwargs"]["change_context"]
    assert "必须保留的旧功能" in rebuild_context
    assert "重新开始按钮" in rebuild_context


async def _iteration_id_for_version(version_id: int) -> int:
    async with host.sessions() as session:
        version = await session.get(Studio_versions, version_id)
        assert version is not None and version.iteration_id is not None
        return version.iteration_id


async def test_outline_revision_patch_maps_unique_name_and_records_audit(client):
    """模型把 update key 写成区块名称：唯一命中父区块时映射并写入审计清单。"""
    parent_outline = {
        "title": "2048",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "list", "name": "列表", "blocks": []},
        ],
        "features": ["首页", "列表"],
        "interactions": [],
        "seed_data": [],
    }
    html = _marked_html(("hero", "<h1>首页</h1>"), ("list", "<ul></ul>"))
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)
    iteration_id = await _iteration_id_for_version(base_id)

    host.state["patch_mode"] = "name_key"
    calls_before = len(host.state["calls"])
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/outline",
            json={
                "requirement": "把首页标题改大",
                "base_version_id": base_id,
                "change_kind": "revision",
                "iteration_id": iteration_id,
            },
        )
    finally:
        host.state["patch_mode"] = ""

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["generation_mode"] == "outline_patch"
    sections = data["outline"]["sections"]
    assert sections[0]["key"] == "hero"
    assert sections[0]["name"] == "新首页"
    patch_calls = host.state["calls"][calls_before:]
    patch_calls = [row for row in patch_calls if row["stage"] == "outline_patch"]
    assert len(patch_calls) == 1
    assert patch_calls[0]["kwargs"]["strict_keys"] is False

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, iteration_id)
    manifest = iteration.context_manifest_dict()
    assert manifest["outline_patch_attempts"] == 1
    assert manifest["outline_patch_key_mappings"] == [
        {"from": "首页", "to": "hero", "matched_by": "normalized_key"}
    ]


async def test_outline_revision_patch_unmatched_key_retries_with_strict_keys(client):
    """无法唯一匹配时只重试一次，且重试提示词带上父 key 列表与失败原因。"""
    parent_outline = {
        "title": "2048",
        "sections": [
            {"key": "hero", "name": "首页", "blocks": []},
            {"key": "list", "name": "列表", "blocks": []},
        ],
        "features": ["首页", "列表"],
        "interactions": [],
        "seed_data": [],
    }
    html = _marked_html(("hero", "<h1>首页</h1>"), ("list", "<ul></ul>"))
    project_id, base_id = await _seed_revision_base(client, html, parent_outline)
    iteration_id = await _iteration_id_for_version(base_id)

    host.state["patch_mode"] = "unmatched_key"
    calls_before = len(host.state["calls"])
    try:
        blocked = await client.post(
            f"{API}/projects/{project_id}/outline",
            json={
                "requirement": "把首页标题改大",
                "base_version_id": base_id,
                "change_kind": "revision",
                "iteration_id": iteration_id,
            },
        )
    finally:
        host.state["patch_mode"] = ""

    assert blocked.status_code == 409, blocked.text
    pending = blocked.json()["details"]["pending"]
    assert pending["type"] == "full_rebuild"
    assert pending["reason"] == "outline_patch_failed:update_key_missing"
    patch_calls = [
        row for row in host.state["calls"][calls_before:] if row["stage"] == "outline_patch"
    ]
    assert len(patch_calls) == 2
    assert patch_calls[0]["kwargs"]["strict_keys"] is False
    assert patch_calls[1]["kwargs"]["strict_keys"] is True
    assert "update_key_missing" in patch_calls[1]["kwargs"]["failure_reason"]
    # 失败后不得静默整页重做。
    assert not [row for row in host.state["calls"][calls_before:] if row["stage"] == "outline"]

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, iteration_id)
    manifest = iteration.context_manifest_dict()
    audit = manifest["outline_patch_audit"]
    assert [item["ok"] for item in audit] == [False, False]
    assert "update_key_missing" in audit[0]["error"]


async def test_section_patch_missing_markers_fails_without_feature_removal(client):
    """分节补丁丢标记按补丁失败处理，不进入功能覆盖检查、不产生 feature_removal。"""
    current = json.loads(json.dumps(TWO_SECTION_OUTLINE))
    current["sections"][0]["name"] = "新首页"
    current["sections"] = current["sections"][:1]  # 同时移除「页脚」，若做覆盖检查会报移除
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, TWO_SECTION_OUTLINE)

    host.state["patch_mode"] = "invalid_section"
    calls_before = len(host.state["calls"])
    try:
        blocked = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "把首页标题改大并删除页脚",
                "outline": current,
                "base_version_id": base_id,
                "change_kind": "revision",
                "revision_note": "把首页标题改大并删除页脚",
            },
        )
    finally:
        host.state["patch_mode"] = ""

    assert blocked.status_code == 409, blocked.text
    error = blocked.json()
    assert error["code"] == "STUDIO_CHANGE_NEEDS_CONFIRMATION"
    pending = error["details"]["pending"]
    assert pending["type"] == "full_rebuild"
    assert pending["reason"].startswith("section_patch_failed:")
    assert "feature_removal" not in pending["type"]
    section_calls = [
        row for row in host.state["calls"][calls_before:] if row["stage"] == "section_patch"
    ]
    assert len(section_calls) == 2
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, error["details"]["iteration_id"])
    manifest = iteration.context_manifest_dict()
    assert manifest["pending_confirmation"]["type"] == "full_rebuild"
    assert "feature_contract" not in manifest
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert len(detail["versions"]) == 1


async def test_renamed_section_does_not_trigger_feature_removal(client):
    """区块 key 不变、只改名称时功能契约按 key 匹配，不报移除。"""
    current = json.loads(json.dumps(TWO_SECTION_OUTLINE))
    current["sections"][0]["name"] = "新首页"
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, TWO_SECTION_OUTLINE)

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把首页标题改大",
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "把首页标题改大",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    contract = iteration.context_manifest_dict()["feature_contract"]
    assert contract["action"] == "pass"
    assert contract["unexplained_removals"] == []
    assert contract["renamed"] == [{"key": "hero", "from": "首页", "to": "新首页"}]


async def _handoffs(client, project_id: int):
    response = await client.get(f"{API}/projects/{project_id}/agents/handoffs")
    assert response.status_code == 200, response.text
    return response.json()["handoffs"]


async def test_changes_generation_records_review_handoff(client, monkeypatch):
    """Reviewer 质检：/changes 生成路径同样写一条 review 交接记录。"""
    monkeypatch.setenv("APP_MULTI_AGENT_ENABLED", "true")
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client, "变更质检")

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert response.status_code == 200, response.text

    review = next(
        row for row in await _handoffs(client, project_id) if row["stage"] == "review"
    )
    assert (review["from_role"], review["to_role"]) == ("engineer", "reviewer")
    assert review["status"] == "completed"
    assert review["payload"]["passed"] is True


async def test_changes_manual_edit_writes_no_review_handoff(client, monkeypatch):
    """手动编辑不经 Agent：开关打开时也不产生 review 交接记录。"""
    monkeypatch.setenv("APP_MULTI_AGENT_ENABLED", "true")
    requirement = "记录每日饮水"
    fixture = _fixture(requirement)
    project_id = await _create_project(client, "手改质检")
    first = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": requirement,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )
    assert first.status_code == 200
    base_version_id = first.json()["version"]["id"]

    response = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "手动编辑源码",
            "html": HTML,
            "base_version_id": base_version_id,
        },
    )
    assert response.status_code == 200
    stages = [row["stage"] for row in await _handoffs(client, project_id)]
    assert stages.count("review") == 1


TWO_SECTION_OUTLINE = {
    "title": "饮水",
    "sections": [
        {"key": "hero", "name": "首页", "blocks": []},
        {"key": "footer", "name": "页脚", "blocks": []},
    ],
    "interactions": [],
    "seed_data": [],
}


async def test_section_patch_identical_output_is_failure_not_fake_version(client):
    """分节补丁原样返回父区块：必须判失败、带旧页重试、仍失败返回 409，且不写版本。"""
    current = json.loads(json.dumps(TWO_SECTION_OUTLINE))
    current["sections"][0]["name"] = "新首页"
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, TWO_SECTION_OUTLINE)

    host.state["patch_mode"] = "no_change"
    calls_before = len(host.state["calls"])
    try:
        blocked = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "把首页标题改大",
                "outline": current,
                "base_version_id": base_id,
                "change_kind": "revision",
                "revision_note": "把首页标题改大",
            },
        )
    finally:
        host.state["patch_mode"] = ""
    assert blocked.status_code == 409, blocked.text
    error = blocked.json()
    assert error["code"] == "STUDIO_CHANGE_NEEDS_CONFIRMATION"
    pending = error["details"]["pending"]
    assert pending["type"] == "full_rebuild"
    assert pending["reason"] == "section_patch_failed:patched_html_unchanged"
    new_calls = host.state["calls"][calls_before:]
    section_calls = [row for row in new_calls if row["stage"] == "section_patch"]
    assert len(section_calls) == 2
    assert section_calls[0]["kwargs"].get("parent_html") is None
    assert "<p>页脚</p>" in section_calls[1]["kwargs"]["parent_html"]
    # 没有整页重做，也没有写新版本 / 更新 current_version。
    assert not [row for row in new_calls if row["stage"] == "artifact"]
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert len(detail["versions"]) == 1

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把首页标题改大",
            "outline": current,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "把首页标题改大",
            "generation_mode": "fallback",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["generation_mode"] == "fallback"
    assert confirmed.json()["version"]["version_no"] == 2


async def test_section_patch_retries_once_then_succeeds_when_output_changes(client):
    """第一次原样返回、第二次生成真实修改：只在第二次成功后发布。"""
    current = json.loads(json.dumps(TWO_SECTION_OUTLINE))
    current["sections"][0]["name"] = "新首页"
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, TWO_SECTION_OUTLINE)

    host.state["patch_mode"] = "no_change_once"
    calls_before = len(host.state["calls"])
    try:
        response = await client.post(
            f"{API}/projects/{project_id}/changes",
            json={
                "requirement": "把首页标题改大",
                "outline": current,
                "base_version_id": base_id,
                "change_kind": "revision",
                "revision_note": "把首页标题改大",
            },
        )
    finally:
        host.state["patch_mode"] = ""
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["generation_mode"] == "section_patch"
    assert "新首页" in body["artifact_html"]
    section_calls = [
        row for row in host.state["calls"][calls_before:] if row["stage"] == "section_patch"
    ]
    assert len(section_calls) == 2
    assert section_calls[0]["kwargs"].get("parent_html") is None
    assert "<p>页脚</p>" in section_calls[1]["kwargs"]["parent_html"]
    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
    assert iteration.context_manifest_dict()["section_patch_attempts"] == 2


async def test_layout_revision_requires_full_rebuild_without_section_patch(client):
    """布局/动画类修改不能只走 HTML 区块补丁：直接 409，确认后才整页重做。"""
    project_id, base_id = await _seed_revision_base(
        client, PARENT_2048_HTML, PARENT_2048_OUTLINE
    )
    note = "修复布局问题：所有棋子都叠在棋盘的左上角，生成动画也不对"

    calls_before = len(host.state["calls"])
    blocked = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": note,
            "outline": PARENT_2048_OUTLINE,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": note,
        },
    )
    assert blocked.status_code == 409, blocked.text
    pending = blocked.json()["details"]["pending"]
    assert pending["type"] == "full_rebuild"
    assert pending["reason"] == "layout_patch_requires_rebuild"
    blocked_calls = host.state["calls"][calls_before:]
    assert not [row for row in blocked_calls if row["stage"] == "section_patch"]
    assert not [row for row in blocked_calls if row["stage"] == "artifact"]
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert len(detail["versions"]) == 1

    confirmed = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": note,
            "outline": PARENT_2048_OUTLINE,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": note,
            "generation_mode": "fallback",
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["generation_mode"] == "fallback"
    artifact_calls = [row for row in host.state["calls"] if row["stage"] == "artifact"]
    assert artifact_calls
    artifact_kwargs = artifact_calls[-1]["kwargs"]
    # 整页重做必须看到父页面本体与父功能合同（4×4、最高分、重开按钮）。
    assert "best2048" in artifact_kwargs["context"]
    assert "const SIZE = 4;" in artifact_kwargs["context"]
    assert "必须保留的旧功能" in artifact_kwargs["change_context"]
    assert "4×4 棋盘" in artifact_kwargs["change_context"]
    assert "重新开始按钮" in artifact_kwargs["change_context"]


async def test_unchanged_outline_does_not_duplicate_parent_version(client):
    """Outline 与父版本一致时分节补丁无从下手：409 且不产生与父版本相同的新版本。"""
    html = _marked_html(("hero", "<h1>旧</h1>"), ("footer", "<p>页脚</p>"))
    project_id, base_id = await _seed_revision_base(client, html, TWO_SECTION_OUTLINE)

    calls_before = len(host.state["calls"])
    blocked = await client.post(
        f"{API}/projects/{project_id}/changes",
        json={
            "requirement": "把首页标题改大",
            "outline": TWO_SECTION_OUTLINE,
            "base_version_id": base_id,
            "change_kind": "revision",
            "revision_note": "把首页标题改大",
        },
    )
    assert blocked.status_code == 409, blocked.text
    pending = blocked.json()["details"]["pending"]
    assert pending["reason"] == "section_patch_no_change:no_affected_sections"
    assert host.state["calls"][calls_before:] == []
    detail = (await client.get(f"{API}/projects/{project_id}")).json()
    assert detail["project"]["current_version"] == 1
    assert len(detail["versions"]) == 1
