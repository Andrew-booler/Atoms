"""后端-单元：services/studio_ai.py 各阶段输出预算。

用录制式替身替换 AIHubService，不发网络请求，只校验传给模型请求的 max_completion_tokens（含思考预算换算）。
"""

import json

from schemas.aihub import GenTxtResponse
from services import studio_ai

PLAN_JSON = json.dumps(
    {"summary": "计划", "steps": [{"title": "步骤"}], "files": [], "stack": []},
    ensure_ascii=False,
)
OUTLINE_JSON = json.dumps(
    {
        "title": "原型",
        "sections": [{"name": "区块", "blocks": ["内容项"]}],
        "interactions": [],
        "seed_data": [],
    },
    ensure_ascii=False,
)
HTML = "<!DOCTYPE html><html><head></head><body><h1>原型</h1></body></html>"


class _RecordingService:
    """记录每次请求的替身，返回固定内容。"""

    def __init__(self, content: str):
        self.content = content
        self.requests = []
        self.timeouts = []

    async def gentxt(self, request, *, timeout=None):
        self.requests.append(request)
        self.timeouts.append(timeout)
        return GenTxtResponse(content=self.content, model=request.model)


def _patch(monkeypatch, content: str) -> _RecordingService:
    service = _RecordingService(content)
    monkeypatch.setattr(studio_ai, "AIHubService", lambda **kwargs: service)
    return service


async def test_stage_max_tokens_defaults_thinking_disabled(monkeypatch):
    """默认关闭思考：可见预算 + 1024 余量（plan 2624 / outline 3224 / artifact 7168）。"""
    monkeypatch.delenv("APP_AI_ENABLE_THINKING", raising=False)
    plan_service = _patch(monkeypatch, PLAN_JSON)
    await studio_ai.generate_plan("做一个待办清单", project_name="待办")
    assert plan_service.requests[0].max_completion_tokens == 1600 + 1024

    outline_service = _patch(monkeypatch, OUTLINE_JSON)
    await studio_ai.generate_outline("做一个待办清单", {"summary": "计划", "steps": []})
    assert outline_service.requests[0].max_completion_tokens == 2200 + 1024

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("做一个待办清单", {"summary": "计划"}, {"title": "原型"})
    assert artifact_service.requests[0].max_completion_tokens == 6144 + 1024


async def test_stage_request_tokens_thinking_enabled(monkeypatch):
    """开启思考：可见预算 + thinking_budget(2048) + 1024 余量，artifact 总量 9216。"""
    monkeypatch.setenv("APP_AI_ENABLE_THINKING", "true")
    monkeypatch.delenv("APP_STUDIO_THINKING_BUDGET", raising=False)

    plan_service = _patch(monkeypatch, PLAN_JSON)
    await studio_ai.generate_plan("做一个待办清单", project_name="待办")
    assert plan_service.requests[0].max_completion_tokens == 1600 + 2048 + 1024

    outline_service = _patch(monkeypatch, OUTLINE_JSON)
    await studio_ai.generate_outline("做一个待办清单", {"summary": "计划", "steps": []})
    assert outline_service.requests[0].max_completion_tokens == 2200 + 2048 + 1024

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("做一个待办清单", {"summary": "计划"}, {"title": "原型"})
    assert artifact_service.requests[0].max_completion_tokens == 6144 + 2048 + 1024 == 9216


async def test_stage_max_tokens_env_override(monkeypatch):
    """各阶段可见预算可由独立环境变量覆盖，互不影响。"""
    monkeypatch.setenv("APP_STUDIO_PLAN_MAX_TOKENS", "1200")
    monkeypatch.setenv("APP_STUDIO_OUTLINE_MAX_TOKENS", "1800")
    monkeypatch.setenv("APP_STUDIO_ARTIFACT_MAX_TOKENS", "8192")
    monkeypatch.delenv("APP_AI_ENABLE_THINKING", raising=False)

    plan_service = _patch(monkeypatch, PLAN_JSON)
    await studio_ai.generate_plan("做一个待办清单", project_name="待办")
    assert plan_service.requests[0].max_completion_tokens == 1200 + 1024

    outline_service = _patch(monkeypatch, OUTLINE_JSON)
    await studio_ai.generate_outline("做一个待办清单", {"summary": "计划", "steps": []})
    assert outline_service.requests[0].max_completion_tokens == 1800 + 1024

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("做一个待办清单", {"summary": "计划"}, {"title": "原型"})
    assert artifact_service.requests[0].max_completion_tokens == 8192 + 1024


async def test_stage_max_tokens_env_invalid_falls_back(monkeypatch):
    """环境变量非法时回落默认值，不影响生成。"""
    monkeypatch.setenv("APP_STUDIO_ARTIFACT_MAX_TOKENS", "not-a-number")
    monkeypatch.delenv("APP_AI_ENABLE_THINKING", raising=False)

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("做一个待办清单", {"summary": "计划"}, {"title": "原型"})
    assert artifact_service.requests[0].max_completion_tokens == 6144 + 1024


async def test_stage_timeout_defaults(monkeypatch):
    """artifact 使用放宽后的 120s；plan/outline 保持 60s。"""
    monkeypatch.delenv("APP_AI_STAGE_PLAN_TIMEOUT", raising=False)
    monkeypatch.delenv("APP_AI_STAGE_OUTLINE_TIMEOUT", raising=False)
    monkeypatch.delenv("APP_AI_STAGE_ARTIFACT_TIMEOUT", raising=False)
    monkeypatch.delenv("APP_AI_ENABLE_THINKING", raising=False)

    plan_service = _patch(monkeypatch, PLAN_JSON)
    await studio_ai.generate_plan("做一个待办清单", project_name="待办")
    assert plan_service.timeouts[0] == 60.0

    outline_service = _patch(monkeypatch, OUTLINE_JSON)
    await studio_ai.generate_outline("做一个待办清单", {"summary": "计划", "steps": []})
    assert outline_service.timeouts[0] == 60.0

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("做一个待办清单", {"summary": "计划"}, {"title": "原型"})
    assert artifact_service.timeouts[0] == 120.0


async def test_stage_timeout_env_override_for_artifact(monkeypatch):
    """artifact 超时可由 APP_AI_STAGE_ARTIFACT_TIMEOUT 覆盖。"""
    monkeypatch.setenv("APP_AI_STAGE_ARTIFACT_TIMEOUT", "180")
    monkeypatch.delenv("APP_AI_ENABLE_THINKING", raising=False)

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("做一个待办清单", {"summary": "计划"}, {"title": "原型"})
    assert artifact_service.timeouts[0] == 180.0


async def test_generate_artifact_keeps_parent_html_even_with_change_context(monkeypatch):
    """分层上下文存在时父版本 HTML 仍必须进入提示词，不能整页凭空重写。"""
    service = _patch(monkeypatch, HTML)
    parent = (
        "<!DOCTYPE html><html><body><main>"
        "<script>const SIZE = 4; const KEY = 'best2048';</script>"
        "</main></body></html>"
    )
    await studio_ai.generate_artifact(
        "修复棋子生成动画与对齐",
        {"summary": "小改", "steps": []},
        {"title": "2048", "sections": []},
        context=parent,
        change_context="【L0 本次变更（必保）】\n需求：修复动画",
    )
    prompt = service.requests[0].messages[1].content
    assert "父版本完整 HTML" in prompt
    assert "best2048" in prompt
    assert "【L0 本次变更（必保）】" in prompt


async def test_generate_outline_patch_retry_prompt_lists_all_parent_keys(monkeypatch):
    """补丁校验失败后的重试必须把父 Outline 的全部 key 与失败原因送进提示词。"""
    service = _patch(monkeypatch, json.dumps({"operations": []}))
    parent = {
        "title": "2048",
        "sections": [
            {"key": "score", "name": "计分", "blocks": []},
            {"key": "board", "name": "棋盘", "blocks": []},
        ],
    }
    await studio_ai.generate_outline_patch(
        "修复移动逻辑",
        parent,
        strict_keys=True,
        failure_reason="update_key_missing",
    )
    prompt = service.requests[0].messages[1].content
    assert "上一次补丁未通过校验" in prompt
    assert "update_key_missing" in prompt
    assert '"score"' in prompt and '"board"' in prompt
    assert "逐字复用" in prompt


async def test_generate_outline_patch_first_attempt_has_no_strict_block(monkeypatch):
    service = _patch(monkeypatch, json.dumps({"operations": []}))
    parent = {"title": "2048", "sections": [{"key": "board", "name": "棋盘"}]}
    await studio_ai.generate_outline_patch("修复移动逻辑", parent)
    prompt = service.requests[0].messages[1].content
    assert "上一次补丁未通过校验" not in prompt


async def test_generate_section_patch_full_parent_only_on_retry(monkeypatch):
    """首次只送受影响区块；重试时才追加完整父页面，且仍要求只输出目标区块。"""
    service = _patch(monkeypatch, HTML)
    parent = "<!DOCTYPE html><html><body><main>FULL_PARENT_TOKEN</main></body></html>"
    args = (
        "修复动画",
        {"summary": "小改", "steps": []},
        {"title": "2048", "sections": [{"key": "tiles", "name": "棋子"}]},
        [{"op": "update", "key": "tiles"}],
        '<section id="tiles">旧动画</section>',
        "",
    )
    await studio_ai.generate_section_patch(*args)
    first_prompt = service.requests[0].messages[1].content
    assert "FULL_PARENT_TOKEN" not in first_prompt

    await studio_ai.generate_section_patch(*args, parent_html=parent)
    retry_prompt = service.requests[1].messages[1].content
    assert "FULL_PARENT_TOKEN" in retry_prompt
    assert "仍然只输出本次需要替换的区块" in retry_prompt
    assert "只输出 add/update 区块" in retry_prompt
