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
    assert second.status_code == 200
    body = second.json()

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    assert iteration is not None and version is not None
    assert iteration.change_kind == "revision"
    assert iteration.iteration_no == 2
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


async def test_revision_remove_only_is_deterministic_and_invalid_patch_falls_back(client):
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

    host.state["patch_mode"] = "invalid_section"
    try:
        current = json.loads(json.dumps(parent_outline))
        current["sections"][0]["name"] = "新首页"
        fallback = await client.post(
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
    assert fallback.status_code == 200
    assert fallback.json()["generation_mode"] == "fallback"
    assert fallback.json()["fallback_reason"].startswith("section_patch_failed:")


async def test_revision_remove_with_dangling_reference_falls_back(client):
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
    assert response.status_code == 200
    body = response.json()
    assert body["generation_mode"] == "fallback"
    assert body["fallback_reason"].startswith("section_patch_failed:dangling_references:")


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


async def test_feature_silent_removal_is_flagged_and_explained_to_user(client):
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
    assert response.status_code == 200
    body = response.json()

    async with host.sessions() as session:
        iteration = await session.get(StudioIteration, body["iteration_id"])
        version = await session.get(Studio_versions, body["version"]["id"])
    contract = iteration.context_manifest_dict()["feature_contract"]
    assert contract["action"] == "flagged"
    assert contract["confirmation"]["decision"] == "not_intended"
    labels = [item["label"] for item in contract["unexplained_removals"]]
    assert "今日记录" in labels
    assert "未在需求中明确说明" in body["message"]["content"]
    snapshot = json.loads(version.feature_snapshot)
    assert [item["label"] for item in snapshot["features"]] == ["记录饮水量", "首页"]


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
