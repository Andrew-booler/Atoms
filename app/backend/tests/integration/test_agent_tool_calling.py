"""Phase 6 第三块：Agent 只读工具 function-calling 接口集成测试。

真实路由 + 真实 PostgreSQL 测试 schema；模型边界用录制式替身，零真实 AI 调用。
覆盖：模型请求工具 → 执行 → 结果回注 → 最终结果，以及开关关闭时的旧版请求形状。
"""
import json

from sqlalchemy import text

from schemas.aihub import GenTxtResponse, ToolCall
from services import studio_ai, studio_output, tool_executor
from testing import studio_app as host

API = "/api/v1/studio"
FLAG = tool_executor.TOOL_FRAMEWORK_FLAG
CHECKPOINT_FLAG = "APP_STUDIO_CHECKPOINT_ENABLED"
PLAN_JSON = json.dumps(
    {
        "summary": "生成任务看板",
        "steps": [{"title": "搭建列表", "detail": "实现可增删的任务列表"}],
        "files": [{"path": "index.html", "purpose": "单文件应用"}],
    },
    ensure_ascii=False,
)
PROJECT_NAME = "函数调用项目"


class _FakeService:
    """第一轮请求工具，第二轮给出最终计划；记录全部请求用于断言。"""

    def __init__(self):
        self.requests = []

    async def gentxt(self, request, *, timeout=None):
        self.requests.append(request)
        if len(self.requests) == 1 and request.tools:
            return GenTxtResponse(
                content="",
                model=request.model,
                usage={"total_tokens": 12},
                tool_calls=[
                    ToolCall(id="call-1", name="project_overview", arguments="{}")
                ],
            )
        return GenTxtResponse(content=PLAN_JSON, model=request.model, usage={"total_tokens": 8})


def _patch(monkeypatch) -> _FakeService:
    fake = _FakeService()
    monkeypatch.setattr(studio_ai, "AIHubService", lambda **kwargs: fake)
    monkeypatch.setattr(studio_output, "_provider", studio_output.RealOutputProvider())
    return fake


async def _create_project(client) -> int:
    response = await client.post(
        f"{API}/projects", json={"name": PROJECT_NAME, "description": ""}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _plan(client, project_id: int):
    return await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": "做一个任务看板"}
    )


async def test_model_tool_call_executes_and_reinjects(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.delenv("APP_MULTI_AGENT_ENABLED", raising=False)
    monkeypatch.delenv(tool_executor.TOOL_DISABLED_FLAG, raising=False)
    fake = _patch(monkeypatch)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text
    assert response.json()["plan"]["summary"] == "生成任务看板"
    assert len(fake.requests) == 2

    first = fake.requests[0]
    assert first.tool_choice == "auto"
    assert [tool["function"]["name"] for tool in first.tools] == [
        "artifact_digest",
        "project_overview",
        "security_scan",
        "version_history",
    ]

    second = fake.requests[1]
    assert second.tools is not None
    tool_messages = [message for message in second.messages if message.role == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0].tool_call_id == "call-1"
    payload = json.loads(tool_messages[0].content)
    assert payload["ok"] is True
    assert payload["result"]["name"] == PROJECT_NAME
    assert payload["result"]["id"] == project_id
    # 不泄露内部实现字段。
    assert "user_id" not in json.dumps(payload)


async def test_flag_off_keeps_old_request_shape(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    fake = _patch(monkeypatch)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text
    assert len(fake.requests) == 1

    request = fake.requests[0]
    assert request.tools is None
    assert request.tool_choice is None
    assert [message.role for message in request.messages] == ["system", "user"]
    # 提示词与旧版逐字一致（未注入任何工具说明）。
    assert request.messages[0].content == studio_ai.PROMPT_SYSTEM


async def test_checkpoint_records_tool_summary_only(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    monkeypatch.setenv(CHECKPOINT_FLAG, "true")
    _patch(monkeypatch)
    project_id = await _create_project(client)

    response = await _plan(client, project_id)
    assert response.status_code == 200, response.text

    async with host.engine.connect() as connection:
        rows = (
            await connection.execute(
                text(
                    f'SELECT stage, payload_json FROM "{host.SCHEMA}".studio_iteration_steps ORDER BY id'
                )
            )
        ).all()
    plan_rows = [row for row in rows if row[0] == "plan" and row[1]]
    assert plan_rows
    payload = json.loads(plan_rows[-1][1])
    assert payload["tool_calls"]["calls"] == 1
    assert payload["tool_calls"]["tools"] == ["project_overview"]
    # 只存摘要：工具结果正文（项目名）不落库。
    assert PROJECT_NAME not in plan_rows[-1][1]
