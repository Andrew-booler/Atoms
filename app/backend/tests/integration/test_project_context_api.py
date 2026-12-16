"""Phase 11：工作区上下文与知识条目接口集成测试。

真实路由 + 真实 PostgreSQL；AI 边界由测试宿主受控提供者（零真实调用）。
"""
import pytest

from services import project_context
from testing import studio_app as host

API = "/api/v1/studio"
FLAG = project_context.CONTEXT_FLAG


async def _create_project(client, name: str = "上下文") -> int:
    response = await client.post(
        f"{API}/projects", json={"name": name, "description": ""}
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _plan(client, project_id: int, requirement: str = "做一个待办清单"):
    return await client.post(
        f"{API}/projects/{project_id}/plan", json={"requirement": requirement}
    )


async def test_context_defaults_to_empty_and_disabled(client, monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client)

    response = await client.get(f"{API}/projects/{project_id}/context")

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "project_id": project_id,
        "system_prompt": "",
        "enabled": False,
        "knowledge_count": 0,
        "prompt_char_limit": 1000,
        "updated_at": None,
    }


async def test_context_upsert_overwrites_single_row(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client)

    first = await client.put(
        f"{API}/projects/{project_id}/context",
        json={"system_prompt": "使用蓝色主色，移动端优先"},
    )
    assert first.status_code == 200
    assert first.json()["system_prompt"] == "使用蓝色主色，移动端优先"
    assert first.json()["enabled"] is True
    assert first.json()["updated_at"] is not None

    second = await client.put(
        f"{API}/projects/{project_id}/context", json={"system_prompt": "改用绿色主色"}
    )
    assert second.status_code == 200

    current = await client.get(f"{API}/projects/{project_id}/context")
    assert current.json()["system_prompt"] == "改用绿色主色"


async def test_context_rejects_prompt_over_char_limit(client):
    project_id = await _create_project(client)

    response = await client.put(
        f"{API}/projects/{project_id}/context", json={"system_prompt": "长" * 1001}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "INTERNAL_VALIDATION_FAILED"


async def test_knowledge_create_list_and_delete(client):
    project_id = await _create_project(client)

    created = await client.post(
        f"{API}/projects/{project_id}/knowledge",
        json={"title": "配色规范", "content": "主色 #2563eb，背景 #f8fafc"},
    )
    assert created.status_code == 201, created.text
    entry = created.json()
    assert entry["id"] > 0
    assert entry["title"] == "配色规范"

    await client.post(
        f"{API}/projects/{project_id}/knowledge",
        json={"title": "", "content": "按钮点击后必须有反馈"},
    )

    listing = await client.get(f"{API}/projects/{project_id}/knowledge")
    assert listing.status_code == 200
    body = listing.json()
    assert body["count"] == 2
    assert [item["id"] for item in body["entries"]] == sorted(
        [item["id"] for item in body["entries"]], reverse=True
    )

    replaced = await client.delete(f"{API}/projects/{project_id}/knowledge/{entry['id']}")
    assert replaced.status_code == 200
    assert replaced.json() == {"deleted": True, "id": entry["id"]}

    listing = await client.get(f"{API}/projects/{project_id}/knowledge")
    assert listing.json()["count"] == 1

    context = await client.get(f"{API}/projects/{project_id}/context")
    assert context.json()["knowledge_count"] == 1


async def test_knowledge_rejects_over_limit_input(client):
    project_id = await _create_project(client)

    too_long = await client.post(
        f"{API}/projects/{project_id}/knowledge",
        json={"title": "t", "content": "长" * 2001},
    )
    assert too_long.status_code == 422
    assert too_long.json()["code"] == "INTERNAL_VALIDATION_FAILED"

    empty = await client.post(
        f"{API}/projects/{project_id}/knowledge", json={"title": "t", "content": ""}
    )
    assert empty.status_code == 422

    long_title = await client.post(
        f"{API}/projects/{project_id}/knowledge",
        json={"title": "长" * 121, "content": "正文"},
    )
    assert long_title.status_code == 422


async def test_missing_knowledge_returns_domain_error(client):
    project_id = await _create_project(client)

    response = await client.delete(f"{API}/projects/{project_id}/knowledge/999999")

    assert response.status_code == 404
    assert response.json()["code"] == "STUDIO_KNOWLEDGE_NOT_FOUND"


@pytest.mark.parametrize(
    ("method", "path", "payload"),
    [
        ("get", "/context", None),
        ("put", "/context", {"system_prompt": "越权写入"}),
        ("get", "/knowledge", None),
        ("post", "/knowledge", {"title": "越权", "content": "越权内容"}),
        ("delete", "/knowledge/1", None),
    ],
)
async def test_other_user_gets_404_on_all_context_routes(
    client, other_headers, method, path, payload
):
    project_id = await _create_project(client)

    response = await client.request(
        method.upper(), f"{API}/projects/{project_id}{path}", json=payload, headers=other_headers
    )

    assert response.status_code == 404
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"


async def test_flag_disabled_keeps_provider_kwargs_and_skips_builder(client, monkeypatch):
    """关闭开关：不创建构建器（零额外查询）。

    Phase 18 起 plan 始终注入 change_context（L0 必保合同），但不得出现 project_context；
    其余参数与旧版保持一致。
    """
    monkeypatch.delenv(FLAG, raising=False)

    def _must_not_construct(self, *args, **kwargs):
        raise AssertionError("开关关闭时不应创建上下文构建器")

    monkeypatch.setattr(project_context.ProjectContextBuilder, "__init__", _must_not_construct)

    project_id = await _create_project(client, "关闭开关")
    response = await _plan(client, project_id)

    assert response.status_code == 200, response.text
    plan_calls = [call for call in host.state["calls"] if call["stage"] == "plan"]
    kwargs = plan_calls[-1]["kwargs"]
    assert set(kwargs) == {"project_name", "profile", "change_context"}
    assert kwargs["project_name"] == "关闭开关"
    assert kwargs["profile"] is None
    assert "【L0 本次变更（必保）】" in kwargs["change_context"]
    assert "不得静默删除" in kwargs["change_context"]
    assert "project_context" not in kwargs


async def test_flag_enabled_injects_prompt_knowledge_and_summary(client, monkeypatch):
    """打开开关：plan 参数在 Phase 18 基础 kwargs 上仅新增 project_context。"""
    monkeypatch.delenv(FLAG, raising=False)
    project_id = await _create_project(client, "打开开关")

    baseline = await _plan(client, project_id, "做一个待办清单")
    assert baseline.status_code == 200, baseline.text
    baseline_kwargs = [
        call for call in host.state["calls"] if call["stage"] == "plan"
    ][-1]["kwargs"]
    host.state["calls"].clear()

    await client.put(
        f"{API}/projects/{project_id}/context",
        json={"system_prompt": "使用蓝色主色，不要使用渐变"},
    )
    await client.post(
        f"{API}/projects/{project_id}/knowledge",
        json={"title": "配色", "content": "待办清单使用蓝色主色"},
    )

    monkeypatch.setenv(FLAG, "true")
    response = await _plan(client, project_id, "生成待办清单页面")

    assert response.status_code == 200, response.text
    injected = [call for call in host.state["calls"] if call["stage"] == "plan"][-1]["kwargs"]
    assert set(injected) - set(baseline_kwargs) == {"project_context"}
    # 除 change_context / project_context 外，其他参数沿用基线形状。
    for key in set(baseline_kwargs) - {"change_context"}:
        assert injected[key] == baseline_kwargs[key]
    text = injected["project_context"]
    assert "【工作区长期说明】" in text
    assert "使用蓝色主色" in text
    assert "【项目知识（按相关性排序）】" in text
    assert "待办清单使用蓝色主色" in text
    assert ".html" not in text
    # Phase 18：change_context 同步带入 L0 需求与 L1 项目上下文。
    change_context_text = injected["change_context"]
    assert "【L0 本次变更（必保）】" in change_context_text
    assert "生成待办清单页面" in change_context_text
    assert "【L1 项目长期上下文（BM25）】" in change_context_text
    assert "待办清单使用蓝色主色" in change_context_text


async def test_context_failure_degrades_and_generation_continues(client, monkeypatch):
    monkeypatch.setenv(FLAG, "true")
    project_id = await _create_project(client, "降级")

    async def _boom(self, query: str):
        raise RuntimeError("受控检索失败")

    monkeypatch.setattr(project_context.ProjectContextBuilder, "collect", _boom)

    response = await _plan(client, project_id)

    assert response.status_code == 200, response.text
    injected = [call for call in host.state["calls"] if call["stage"] == "plan"][-1]["kwargs"]
    assert "project_context" not in injected


async def test_delete_project_removes_context_rows(client):
    project_id = await _create_project(client, "待删除")
    await client.put(
        f"{API}/projects/{project_id}/context", json={"system_prompt": "说明"}
    )
    await client.post(
        f"{API}/projects/{project_id}/knowledge", json={"title": "t", "content": "内容"}
    )

    deleted = await client.delete(f"{API}/projects/{project_id}")
    assert deleted.status_code == 200

    from sqlalchemy import text

    async with host.engine.connect() as conn:
        contexts = await conn.scalar(
            text(f'SELECT count(*) FROM "{host.SCHEMA}".project_contexts')
        )
        knowledge = await conn.scalar(
            text(f'SELECT count(*) FROM "{host.SCHEMA}".project_knowledge')
        )
    assert contexts == 0
    assert knowledge == 0
