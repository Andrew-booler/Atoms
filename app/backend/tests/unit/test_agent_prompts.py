"""Phase 5：按角色的提示词注入（真实模型路径）单元测试。

用录制式替身替换 AIHubService，只校验系统提示词内容，不发网络请求。
"""
import json

import pytest

from schemas.aihub import GenTxtResponse
from services import agent_prompts, agent_roles, studio_ai, studio_output

PLAN_JSON = json.dumps(
    {"summary": "计划", "steps": [{"title": "步骤"}]}, ensure_ascii=False
)
OUTLINE_JSON = json.dumps(
    {
        "title": "原型",
        "sections": [{"name": "区块", "blocks": ["内容"]}],
        "interactions": [],
        "seed_data": [],
    },
    ensure_ascii=False,
)
QUESTIONS_JSON = json.dumps({"questions": []}, ensure_ascii=False)
OPERATIONS_JSON = json.dumps({"operations": []}, ensure_ascii=False)
HTML = "<!DOCTYPE html><html><head></head><body><h1>原型</h1></body></html>"


class _RecordingService:
    """记录每次请求的替身，返回固定内容。"""

    def __init__(self, content: str):
        self.content = content
        self.requests = []

    async def gentxt(self, request, *, timeout=None):
        self.requests.append(request)
        return GenTxtResponse(content=self.content, model=request.model)


def _patch(monkeypatch, content: str) -> _RecordingService:
    service = _RecordingService(content)
    monkeypatch.setattr(studio_ai, "AIHubService", lambda **kwargs: service)
    return service


def _system(request) -> str:
    return request.messages[0].content


def test_instruction_matrix_covers_registry():
    """每个角色声明的阶段都有指令；未声明阶段与非注册角色一律为空。"""
    for role in agent_roles.list_roles():
        for stage in role.stages:
            assert agent_prompts.instruction_for(role.key, stage), (role.key, stage)
        for stage in agent_roles.ALLOWED_STAGES:
            if stage not in role.stages:
                assert agent_prompts.instruction_for(role.key, stage) == ""

    assert agent_prompts.instruction_for(None, "plan") == ""
    assert agent_prompts.instruction_for("", "plan") == ""
    assert agent_prompts.instruction_for("nobody", "plan") == ""
    assert agent_prompts.instruction_for(" REVIEWER ", "artifact") == ""


async def test_prompts_unchanged_when_no_role_instruction(monkeypatch):
    """未下发角色指令时四个生成路径的系统提示词与旧版逐字一致。"""
    plan_service = _patch(monkeypatch, PLAN_JSON)
    await studio_ai.generate_plan("需求", project_name="项目")
    assert _system(plan_service.requests[0]) == studio_ai.PROMPT_SYSTEM

    questions_service = _patch(monkeypatch, QUESTIONS_JSON)
    await studio_ai.generate_questions("需求")
    assert _system(questions_service.requests[0]) == studio_ai.PROMPT_SYSTEM

    outline_service = _patch(monkeypatch, OUTLINE_JSON)
    await studio_ai.generate_outline("需求", {"summary": "计划", "steps": []})
    assert _system(outline_service.requests[0]) == studio_ai.PROMPT_SYSTEM

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact("需求", {"summary": "计划"}, {"title": "原型"})
    assert _system(artifact_service.requests[0]) == studio_ai.ARTIFACT_SYSTEM


async def test_plan_and_questions_append_plan_role_instruction(monkeypatch):
    """plan / questions 使用计划阶段角色指令，追加在系统提示词之后。"""
    instruction = agent_prompts.instruction_for("product_manager", "plan")
    assert instruction

    plan_service = _patch(monkeypatch, PLAN_JSON)
    await studio_ai.generate_plan("需求", project_name="项目", role_instruction=instruction)
    assert _system(plan_service.requests[0]) == (
        f"{studio_ai.PROMPT_SYSTEM}\n\n{instruction}"
    )

    questions_service = _patch(monkeypatch, QUESTIONS_JSON)
    await studio_ai.generate_questions("需求", role_instruction=instruction)
    assert _system(questions_service.requests[0]) == (
        f"{studio_ai.PROMPT_SYSTEM}\n\n{instruction}"
    )


async def test_outline_and_artifact_append_role_instruction(monkeypatch):
    """outline 用架构师指令，artifact 用工程师指令。"""
    outline_instruction = agent_prompts.instruction_for("architect", "outline")
    artifact_instruction = agent_prompts.instruction_for("engineer", "artifact")

    outline_service = _patch(monkeypatch, OUTLINE_JSON)
    await studio_ai.generate_outline(
        "需求", {"summary": "计划", "steps": []}, role_instruction=outline_instruction
    )
    assert _system(outline_service.requests[0]) == (
        f"{studio_ai.PROMPT_SYSTEM}\n\n{outline_instruction}"
    )

    artifact_service = _patch(monkeypatch, HTML)
    await studio_ai.generate_artifact(
        "需求",
        {"summary": "计划"},
        {"title": "原型"},
        role_instruction=artifact_instruction,
    )
    assert _system(artifact_service.requests[0]) == (
        f"{studio_ai.ARTIFACT_SYSTEM}\n\n{artifact_instruction}"
    )


async def test_patch_prompts_append_role_instruction(monkeypatch):
    """增量路径同样带角色指令：Outline 补丁与分节补丁各用对应阶段角色。"""
    outline_instruction = agent_prompts.instruction_for("architect", "outline")
    artifact_instruction = agent_prompts.instruction_for("engineer", "artifact")

    patch_service = _patch(monkeypatch, OPERATIONS_JSON)
    await studio_ai.generate_outline_patch(
        "需求",
        {"title": "原型", "sections": []},
        role_instruction=outline_instruction,
    )
    assert _system(patch_service.requests[0]) == (
        f"{studio_ai.PROMPT_SYSTEM}\n\n{outline_instruction}"
    )

    section_service = _patch(monkeypatch, "<section>x</section>")
    await studio_ai.generate_section_patch(
        "需求",
        {"summary": "计划"},
        {"title": "原型", "sections": []},
        [],
        "",
        "",
        role_instruction=artifact_instruction,
    )
    assert _system(section_service.requests[0]) == (
        f"{studio_ai.SECTION_PATCH_SYSTEM}\n\n{artifact_instruction}"
    )


@pytest.mark.parametrize(
    ("method", "stage", "role", "expected"),
    [
        ("plan", "plan", "data_analyst", "plan"),
        ("questions", "plan", "deep_researcher", "plan"),
        ("outline", "outline", "architect", "outline"),
        ("artifact", "artifact", "engineer", "artifact"),
    ],
)
async def test_real_provider_forwards_role_instruction(
    monkeypatch, method, stage, role, expected
):
    """RealOutputProvider 依据 agent_role 换算角色指令并传给 studio_ai。"""
    captured = {}

    async def _capture(*args, **kwargs):
        captured.update(kwargs)
        return HTML if stage == "artifact" else ({} if method != "questions" else {"questions": []})

    monkeypatch.setattr(studio_ai, f"generate_{method}", _capture)

    provider = studio_output.RealOutputProvider()
    await getattr(provider, method)(
        "需求", **({"plan": {}, "outline": {}} if method in {"outline", "artifact"} else {}),
        agent_role=role,
    )
    assert captured["role_instruction"] == agent_prompts.instruction_for(role, expected)

    captured.clear()
    await getattr(provider, method)(
        "需求", **({"plan": {}, "outline": {}} if method in {"outline", "artifact"} else {})
    )
    assert "role_instruction" not in captured
