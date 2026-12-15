"""Phase 5 ③④：多 Agent 交接记录、审批状态与只读查询路由。

真实路由 + 真实 PostgreSQL；AI 边界仍由测试宿主受控提供者（零真实调用）。
"""
import json

from sqlalchemy import func, select, text

from routers.studio import _plan_request_text
from services import agent_handoffs, studio_output
from testing import studio_app as host

API = "/api/v1/studio"
FLAG = "APP_MULTI_AGENT_ENABLED"
REQ = "增加备注"


async def _create_project(client, name: str = "多 Agent", headers=None) -> int:
    response = await client.post(
        f"{API}/projects", json={"name": name, "description": ""}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _handoffs(client, project_id: int, headers=None, **params):
    response = await client.get(
        f"{API}/projects/{project_id}/agents/handoffs", params=params, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()["handoffs"]


async def _count_handoffs() -> int:
    async with host.engine.connect() as conn:
        return await conn.scalar(select(func.count()).select_from(host.AgentHandoff.__table__))


async def _run_full_flow(client, project_id: int) -> None:
    await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": REQ})
    fixture = studio_output.fixture(REQ)
    await client.post(
        f"{API}/projects/{project_id}/outline",
        json={"requirement": REQ, "plan_summary": _plan_request_text(fixture["plan"])},
    )
    await client.post(
        f"{API}/projects/{project_id}/artifact",
        json={
            "requirement": REQ,
            "plan_summary": _plan_request_text(fixture["plan"]),
            "outline": fixture["outline"],
        },
    )


async def test_disabled_multi_agent_writes_no_handoffs(client, monkeypatch):
    """开关关闭：跑完整流程也不写任何交接记录，行为与单 Agent 等价。"""
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client, "关闭")

    await _run_full_flow(client, project_id)

    assert await _handoffs(client, project_id) == []
    assert await _count_handoffs() == 0


async def test_enabled_multi_agent_records_handoff_chain(client, monkeypatch):
    """③ 开启：三个阶段各写一条记录，Reviewer 质检再写一条 review 记录。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "开启")

    await _run_full_flow(client, project_id)
    rows = await _handoffs(client, project_id)

    assert len(rows) == 4
    assert [(row["from_role"], row["to_role"]) for row in rows] == [
        (None, "team_leader"),
        ("team_leader", "architect"),
        ("architect", "engineer"),
        ("engineer", "reviewer"),
    ]
    assert [row["stage"] for row in rows] == ["plan", "outline", "artifact", "review"]
    assert all(row["status"] == "completed" or row["status"] == "approved" for row in rows)
    assert all(isinstance(row["duration_ms"], int) and row["duration_ms"] >= 0 for row in rows)
    assert all(isinstance(row["payload"], dict) and row["payload"] for row in rows)
    assert all(row["run_id"] for row in rows)


async def test_review_handoff_summarizes_without_artifact_html(client, monkeypatch):
    """Reviewer 质检：只落 passed/blocked/计数摘要，绝不写产物 HTML 或证据。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "质检")

    await _run_full_flow(client, project_id)

    review = next(
        row for row in await _handoffs(client, project_id) if row["stage"] == "review"
    )
    assert review["status"] == "completed"
    assert review["error_code"] is None
    payload = review["payload"]
    assert payload["passed"] is True
    assert payload["blocked"] is False
    assert payload["structure_ok"] is True
    assert set(payload["counts"]) == {"critical", "high", "medium", "low"}
    serialized = json.dumps(payload, ensure_ascii=False)
    assert "<html" not in serialized
    assert "<body" not in serialized


async def test_provider_receives_role_only_when_switch_enabled(client, monkeypatch):
    """角色下发：开关打开时各阶段带 agent_role（含 @mention），关闭时参数与旧版一致。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "角色下发")

    await _run_full_flow(client, project_id)
    roles = {
        call["stage"]: call["kwargs"].get("agent_role")
        for call in host.state["calls"]
    }
    assert roles == {
        "plan": "team_leader",
        "outline": "architect",
        "artifact": "engineer",
    }

    host.state["calls"].clear()
    await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": "@pm 增加备注"}
    )
    mention_call = [call for call in host.state["calls"] if call["stage"] == "plan"][-1]
    assert mention_call["kwargs"]["agent_role"] == "product_manager"

    host.state["calls"].clear()
    monkeypatch.delenv(FLAG, raising=False)
    await _run_full_flow(client, project_id)
    assert host.state["calls"]
    assert all("agent_role" not in call["kwargs"] for call in host.state["calls"])


async def test_plan_handoff_waits_for_approval_then_approved(client, monkeypatch):
    """④ plan 完成 → awaiting_approval；进入 outline（用户确认）→ approved。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "审批")

    await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": REQ})
    rows = await _handoffs(client, project_id)
    assert [row["status"] for row in rows] == ["awaiting_approval"]

    fixture = studio_output.fixture(REQ)
    await client.post(
        f"{API}/projects/{project_id}/outline",
        json={"requirement": REQ, "plan_summary": _plan_request_text(fixture["plan"])},
    )
    rows = await _handoffs(client, project_id)
    statuses = {row["stage"]: row["status"] for row in rows}
    assert statuses["plan"] == "approved"
    assert statuses["outline"] == "completed"


async def test_overdue_approval_is_archived_without_blocking(client, monkeypatch):
    """④ 审批超时：标记 expired + AGENT_APPROVAL_EXPIRED，但 outline 仍成功。"""
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(agent_handoffs.APPROVAL_TIMEOUT_FLAG, "5")
    project_id = await _create_project(client, "超时")

    await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": REQ})
    async with host.engine.begin() as conn:
        await conn.execute(
            text(
                f'UPDATE "{host.SCHEMA}".agent_handoffs '
                "SET created_at = now() - interval '30 minutes'"
            )
        )

    fixture = studio_output.fixture(REQ)
    outline = await client.post(
        f"{API}/projects/{project_id}/outline",
        json={"requirement": REQ, "plan_summary": _plan_request_text(fixture["plan"])},
    )
    assert outline.status_code == 200, outline.text

    plan_row = next(row for row in await _handoffs(client, project_id) if row["stage"] == "plan")
    assert plan_row["status"] == "expired"
    assert plan_row["error_code"] == "AGENT_APPROVAL_EXPIRED"

    # 幂等：再次进入生成阶段时，已归档记录不会被重复更新（updated_at 保持不变）。
    archived_at = plan_row["updated_at"]
    again = await client.post(
        f"{API}/projects/{project_id}/outline",
        json={"requirement": REQ, "plan_summary": _plan_request_text(fixture["plan"])},
    )
    assert again.status_code == 200, again.text
    again_row = next(row for row in await _handoffs(client, project_id) if row["stage"] == "plan")
    assert again_row["status"] == "expired"
    assert again_row["error_code"] == "AGENT_APPROVAL_EXPIRED"
    assert again_row["updated_at"] == archived_at


async def test_failed_stage_records_error_code_and_rethrows(client, monkeypatch):
    """③ 失败：provider 失败仍写 failed 记录（统一错误码 + 耗时），接口返回 502。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "失败")

    await client.post("/__test/fault", json={"stage": "plan", "mode": "crash", "remaining": 1})
    response = await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": REQ})
    assert response.status_code == 502
    assert response.json()["code"] == "STUDIO_PLAN_FAILED"

    rows = await _handoffs(client, project_id)
    assert len(rows) == 1
    assert rows[0]["stage"] == "plan"
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_code"] == "STUDIO_PLAN_FAILED"
    assert rows[0]["to_role"] == "team_leader"
    assert isinstance(rows[0]["duration_ms"], int)


async def test_handoff_query_is_user_scoped(client, other_headers, monkeypatch):
    """③ 只读查询按 user_id + project_id 过滤：越权统一 404。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "私有交接")
    await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": REQ})

    response = await client.get(
        f"{API}/projects/{project_id}/agents/handoffs", headers=other_headers
    )
    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"

    other_project = await _create_project(client, "他人项目", headers=other_headers)
    other_rows = await _handoffs(client, other_project, headers=other_headers)
    assert other_rows == []


async def test_handoff_run_id_filter(client, monkeypatch):
    """查询路由支持按 run_id 过滤，不传时返回项目全部记录。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "过滤")
    await client.post(f"{API}/projects/{project_id}/plan", json={"requirement": REQ})

    rows = await _handoffs(client, project_id)
    run_id = rows[0]["run_id"]
    filtered = await _handoffs(client, project_id, run_id=run_id)
    assert [row["id"] for row in filtered] == [rows[0]["id"]]

    missing = await _handoffs(client, project_id, run_id="run-not-exist")
    assert missing == []


def test_approval_timeout_config_falls_back_to_default(monkeypatch):
    monkeypatch.delenv(agent_handoffs.APPROVAL_TIMEOUT_FLAG, raising=False)
    assert agent_handoffs.approval_timeout_minutes() == 1440

    monkeypatch.setenv(agent_handoffs.APPROVAL_TIMEOUT_FLAG, "not-a-number")
    assert agent_handoffs.approval_timeout_minutes() == 1440

    monkeypatch.setenv(agent_handoffs.APPROVAL_TIMEOUT_FLAG, "0")
    assert agent_handoffs.approval_timeout_minutes() == 0


async def test_mention_assignment_is_visible_in_meta_and_handoff(client, monkeypatch):
    """@角色 指派：计划由被指派角色执行，消息 meta 与交接记录都可追溯。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "指派")

    response = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": "@数据分析师 增加备注"}
    )
    assert response.status_code == 200, response.text

    meta = response.json()["message"]["meta"]
    assert meta["agent_assignment"] == {
        "role": "data_analyst",
        "label": "Data Analyst",
        "mention": "@数据分析师",
        "stages": ["plan"],
    }

    rows = await _handoffs(client, project_id)
    assert len(rows) == 1
    assert rows[0]["stage"] == "plan"
    assert rows[0]["to_role"] == "data_analyst"
    assert rows[0]["payload"]["assigned_by"] == "mention"
    assert rows[0]["payload"]["assigned_role"] == "data_analyst"
    assert rows[0]["payload"]["default_role"] == "team_leader"


async def test_mention_applies_only_to_matching_stage(client, monkeypatch):
    """@角色 只接管其能力阶段：outline 仍是 Architect，不写入指派来源。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "跨阶段")

    requirement = "@pm 增加备注"
    plan = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": requirement}
    )
    assert plan.status_code == 200, plan.text
    fixture = studio_output.fixture(requirement)
    outline = await client.post(
        f"{API}/projects/{project_id}/outline",
        json={"requirement": requirement, "plan_summary": _plan_request_text(fixture["plan"])},
    )
    assert outline.status_code == 200, outline.text

    rows = await _handoffs(client, project_id)
    stages = {row["stage"]: row for row in rows}
    assert stages["plan"]["to_role"] == "product_manager"
    assert stages["plan"]["payload"]["assigned_by"] == "mention"
    assert stages["outline"]["to_role"] == "architect"
    assert "assigned_by" not in stages["outline"]["payload"]


async def test_unknown_mention_returns_validation_error(client, monkeypatch):
    """非法 @角色：422 AGENT_ROLE_UNKNOWN，且不产生任何交接记录。"""
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "非法指派")

    response = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": "@nobody 增加备注"}
    )

    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "AGENT_ROLE_UNKNOWN"
    assert body["details"]["mentions"] == ["@nobody"]
    assert await _handoffs(client, project_id) == []


async def test_disabled_multi_agent_treats_mention_as_plain_text(client, monkeypatch):
    """开关关闭：@角色 原样作为需求文本，不写 meta 指派、不写交接记录。"""
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client, "关闭指派")

    response = await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": "@pm 增加备注"}
    )

    assert response.status_code == 200, response.text
    assert "agent_assignment" not in response.json()["message"]["meta"]
    assert await _handoffs(client, project_id) == []
    assert await _count_handoffs() == 0
