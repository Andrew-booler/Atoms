"""Phase 5 ②③：编排器开关、单 Agent 等价性与交接记录。"""
import json
from typing import Any, Dict, List, Optional

import pytest

from core import error_codes
from core.exceptions import AppError
from services import agent_orchestrator

_VALID_HTML = "<!DOCTYPE html><html><head><title>t</title></head><body><h1>你好</h1></body></html>"
_BLOCKED_HTML = (
    "<!DOCTYPE html><html><body>"
    "<button onclick=\"alert(1)\">点我</button>"
    "</body></html>"
)


class _RecordingHandoffs:
    """记录器替身：只收集调用参数，不触碰数据库。"""

    def __init__(self):
        self.records: List[Dict[str, Any]] = []

    async def record(self, **fields: Any) -> None:
        self.records.append(fields)


class _RecordingProvider:
    """记录每次调用方法与参数，返回固定占位结果。"""

    def __init__(self):
        self.calls: List[Dict[str, Any]] = []

    async def plan(self, requirement: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"method": "plan", "requirement": requirement, **kwargs})
        return {"summary": "plan", "steps": [{"title": "a"}], "files": [{"path": "index.html"}]}

    async def outline(self, requirement: str, plan: dict, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"method": "outline", "requirement": requirement, "plan": plan, **kwargs})
        return {"title": "outline", "sections": [{"name": "s"}]}

    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs: Any) -> str:
        self.calls.append(
            {"method": "artifact", "requirement": requirement, "plan": plan, "outline": outline, **kwargs}
        )
        return "<!DOCTYPE html></html>"


def test_flag_defaults_to_disabled(monkeypatch):
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)

    assert agent_orchestrator.is_multi_agent_enabled() is False
    assert agent_orchestrator.AgentOrchestrator(_RecordingProvider()).enabled is False


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "TRUE"])
def test_flag_accepts_standard_truthy_values(monkeypatch, value):
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, value)

    assert agent_orchestrator.is_multi_agent_enabled() is True


async def test_disabled_orchestrator_is_exactly_single_agent(monkeypatch):
    """关闭时：参数与直调 provider 完全一致，且不读取角色注册表。"""
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)

    def _must_not_be_called(stage):
        raise AssertionError("关闭多 Agent 时不应读取角色注册表")

    monkeypatch.setattr(agent_orchestrator.agent_roles, "role_for_stage", _must_not_be_called)

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, enabled=False)

    await orchestrator.plan("做一个待办清单", project_name="待办", profile="balanced")
    await orchestrator.outline("做一个待办清单", {"summary": "s"}, profile="balanced")
    await orchestrator.artifact("做一个待办清单", {"summary": "s"}, {"title": "t"}, profile="balanced")

    assert provider.calls == [
        {"method": "plan", "requirement": "做一个待办清单", "project_name": "待办", "profile": "balanced"},
        {"method": "outline", "requirement": "做一个待办清单", "plan": {"summary": "s"}, "profile": "balanced"},
        {
            "method": "artifact",
            "requirement": "做一个待办清单",
            "plan": {"summary": "s"},
            "outline": {"title": "t"},
            "profile": "balanced",
        },
    ]


async def test_enabled_orchestrator_injects_stage_roles(monkeypatch):
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider)

    await orchestrator.plan("需求", project_name="项目", profile="balanced")
    await orchestrator.outline("需求", {"summary": "s"}, profile="balanced")
    await orchestrator.artifact("需求", {"summary": "s"}, {"title": "t"}, profile="balanced")

    assert provider.calls[0]["agent_role"] == "team_leader"
    assert provider.calls[1]["agent_role"] == "architect"
    assert provider.calls[2]["agent_role"] == "engineer"


async def test_enabled_orchestrator_keeps_provider_exception_semantics(monkeypatch):
    """编排器不吞异常：provider 抛什么，调用方就收到什么。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    class _BoomProvider(_RecordingProvider):
        async def plan(self, requirement: str, **kwargs: Any):
            raise RuntimeError("upstream boom")

    orchestrator = agent_orchestrator.AgentOrchestrator(_BoomProvider())

    with pytest.raises(RuntimeError, match="upstream boom"):
        await orchestrator.plan("需求", project_name="项目")


async def test_enabled_orchestrator_records_successful_handoff(monkeypatch):
    """③ 成功：阶段边界写一条 completed 记录，含角色链、产物摘要与耗时。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    await orchestrator.plan("需求")
    await orchestrator.outline("需求", {"summary": "s"})
    await orchestrator.artifact("需求", {"summary": "s"}, {"title": "t"})

    assert [item["status"] for item in recorder.records] == ["completed"] * 3
    assert [(item["from_role"], item["to_role"]) for item in recorder.records] == [
        (None, "team_leader"),
        ("team_leader", "architect"),
        ("architect", "engineer"),
    ]
    assert recorder.records[0]["payload"] == {"summary": "plan", "steps": 1, "files": 1}
    assert recorder.records[1]["payload"] == {"title": "outline", "sections": 1, "interactions": 0}
    assert recorder.records[2]["payload"] == {"bytes": len("<!DOCTYPE html></html>".encode("utf-8"))}
    assert all(item["duration_ms"] >= 0 for item in recorder.records)


async def test_enabled_orchestrator_records_failed_handoff_and_rethrows(monkeypatch):
    """③ 失败：写 failed 记录（含统一错误码与耗时）后原样抛出。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()

    class _BoomProvider(_RecordingProvider):
        async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs: Any):
            raise AppError(error_codes.ARTIFACT_TOO_LARGE)

    orchestrator = agent_orchestrator.AgentOrchestrator(_BoomProvider(), handoffs=recorder)

    with pytest.raises(AppError) as excinfo:
        await orchestrator.artifact("需求", {"summary": "s"}, {"title": "t"})

    assert excinfo.value.code == error_codes.ARTIFACT_TOO_LARGE
    assert recorder.records == [
        {
            "stage": "artifact",
            "from_role": "architect",
            "to_role": "engineer",
            "status": "failed",
            "payload": {"reason": "AppError"},
            "error_code": error_codes.ARTIFACT_TOO_LARGE,
            "duration_ms": recorder.records[0]["duration_ms"],
        }
    ]


async def test_enabled_orchestrator_maps_unwrapped_error_to_stage_code(monkeypatch):
    """未包装异常按阶段映射为 STUDIO_*_FAILED，与路由对外错误码一致。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()

    class _BoomProvider(_RecordingProvider):
        async def plan(self, requirement: str, **kwargs: Any):
            raise RuntimeError("boom")

    orchestrator = agent_orchestrator.AgentOrchestrator(_BoomProvider(), handoffs=recorder)

    with pytest.raises(RuntimeError):
        await orchestrator.plan("需求")

    assert recorder.records[0]["error_code"] == error_codes.STUDIO_PLAN_FAILED
    assert recorder.records[0]["status"] == "failed"


async def test_disabled_orchestrator_drops_recorder_and_writes_nothing(monkeypatch):
    """关闭时即使传了记录器也不写任何交接记录（零写入）。"""
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    assert orchestrator.enabled is False
    assert orchestrator.handoffs is None

    await orchestrator.plan("需求")
    await orchestrator.outline("需求", {"summary": "s"})
    await orchestrator.artifact("需求", {"summary": "s"}, {"title": "t"})

    assert recorder.records == []


def test_stage_role_is_none_when_disabled(monkeypatch):
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    assert agent_orchestrator.stage_role("plan") is None

    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")
    assert agent_orchestrator.stage_role("plan").key == "team_leader"


class _StubContext:
    """项目上下文替身：记录查询词，按设定返回文本或抛错。"""

    def __init__(self, text: str = "", error: Optional[Exception] = None):
        self.text = text
        self.error = error
        self.queries: List[str] = []

    async def collect(self, query: str):
        self.queries.append(query)
        if self.error is not None:
            raise self.error

        class _Result:
            pass

        result = _Result()
        result.text = self.text
        return result


async def test_project_context_is_injected_even_when_multi_agent_disabled(monkeypatch):
    """Phase 11 不依赖多 Agent 开关：关闭时也能注入，且参数只多出 project_context。"""
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    context = _StubContext(text="【工作区长期说明】使用蓝色主色")

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        provider, enabled=False, project_context=context
    )

    await orchestrator.plan("做一个待办清单", project_name="待办", profile="balanced")

    assert context.queries == ["做一个待办清单"]
    assert provider.calls == [
        {
            "method": "plan",
            "requirement": "做一个待办清单",
            "project_name": "待办",
            "profile": "balanced",
            "project_context": "【工作区长期说明】使用蓝色主色",
        }
    ]


async def test_project_context_empty_text_keeps_provider_kwargs_unchanged(monkeypatch):
    """上下文为空时不附加任何参数，与关闭开关时逐字一致。"""
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    context = _StubContext(text="")

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, project_context=context)

    await orchestrator.artifact("需求", {"summary": "s"}, {"title": "t"}, profile="balanced")

    assert provider.calls == [
        {
            "method": "artifact",
            "requirement": "需求",
            "plan": {"summary": "s"},
            "outline": {"title": "t"},
            "profile": "balanced",
        }
    ]


async def test_project_context_failure_degrades_without_blocking(monkeypatch):
    """上下文构建失败只记日志：生成继续，provider 参数不包含上下文。"""
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    context = _StubContext(error=RuntimeError("retrieval boom"))

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, project_context=context)

    result = await orchestrator.outline("需求", {"summary": "s"}, profile="balanced")

    assert result == {"title": "outline", "sections": [{"name": "s"}]}
    assert provider.calls == [
        {"method": "outline", "requirement": "需求", "plan": {"summary": "s"}, "profile": "balanced"}
    ]


async def test_project_context_injected_with_multi_agent_role(monkeypatch):
    """多 Agent 开启时上下文与 agent_role 并列传入，不相互覆盖。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")
    context = _StubContext(text="知识：勾选后置灰")

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, project_context=context)

    await orchestrator.outline("需求", {"summary": "s"}, profile="balanced")

    assert provider.calls[0]["agent_role"] == "architect"
    assert provider.calls[0]["project_context"] == "知识：勾选后置灰"


async def test_no_context_builder_when_feature_disabled():
    """开关关闭时路由传 None：不调用构建器、零额外查询。"""
    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, project_context=None)

    await orchestrator.plan("需求", project_name="项目", profile="balanced")

    assert provider.calls == [
        {
            "method": "plan",
            "requirement": "需求",
            "project_name": "项目",
            "profile": "balanced",
        }
    ]


async def test_mention_assigns_plan_stage_to_specialist(monkeypatch):
    """@角色 直接指派：计划阶段由被指派角色执行，并在交接记录中标注来源。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    provider = _RecordingProvider()
    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, handoffs=recorder)

    await orchestrator.plan("@产品经理 做一个活动落地页", project_name="活动")

    assert provider.calls[0]["agent_role"] == "product_manager"
    # 输入原文不改写，保留用户可见的 @mention。
    assert provider.calls[0]["requirement"] == "@产品经理 做一个活动落地页"
    assert recorder.records[0]["to_role"] == "product_manager"
    assert recorder.records[0]["payload"] == {
        "summary": "plan",
        "steps": 1,
        "files": 1,
        "assigned_by": "mention",
        "assigned_role": "product_manager",
        "default_role": "team_leader",
    }


async def test_mention_only_takes_over_supported_stage(monkeypatch):
    """被指派角色不支持的阶段沿用默认绑定，且不写指派来源字段。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    provider = _RecordingProvider()
    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, handoffs=recorder)

    await orchestrator.plan("@pm 需求", project_name="项目")
    await orchestrator.outline("@pm 需求", {"summary": "s"})
    await orchestrator.artifact("@pm 需求", {"summary": "s"}, {"title": "t"})

    assert [call["agent_role"] for call in provider.calls] == [
        "product_manager",
        "architect",
        "engineer",
    ]
    assert "assigned_by" not in recorder.records[1]["payload"]
    assert "assigned_by" not in recorder.records[2]["payload"]


async def test_mention_matching_default_role_keeps_payload_shape(monkeypatch):
    """指派角色与默认角色一致时视作未发生接管，payload 与既有形状一致。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    await orchestrator.outline("@架构师 需求", {"summary": "s"})

    assert recorder.records[0]["to_role"] == "architect"
    assert recorder.records[0]["payload"] == {"title": "outline", "sections": 1, "interactions": 0}


async def test_unknown_mention_raises_validation_error_before_generation(monkeypatch):
    """非法 @角色：按 Phase 16 错误契约返回 422，不调用 provider、不写交接记录。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    provider = _RecordingProvider()
    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, handoffs=recorder)

    with pytest.raises(AppError) as excinfo:
        await orchestrator.plan("@nobody 做一个页面", project_name="项目")

    assert excinfo.value.code == error_codes.AGENT_ROLE_UNKNOWN
    assert excinfo.value.http_status == 422
    assert excinfo.value.details["mentions"] == ["@nobody"]
    assert "product_manager" in excinfo.value.details["available"]
    assert provider.calls == []
    assert recorder.records == []


async def test_disabled_orchestrator_treats_mention_as_plain_text(monkeypatch):
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)

    provider = _RecordingProvider()
    orchestrator = agent_orchestrator.AgentOrchestrator(provider, enabled=False)

    await orchestrator.plan("@pm 做一个页面", project_name="项目")

    assert provider.calls == [
        {"method": "plan", "requirement": "@pm 做一个页面", "project_name": "项目"}
    ]


async def test_review_records_completed_handoff_when_enabled(monkeypatch):
    """Reviewer 质检：结构完整、无阻断项时写一条 completed 的 review 交接。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    report = await orchestrator.review(_VALID_HTML, source="artifact")

    assert report is not None
    assert report["passed"] is True
    assert report["error_code"] is None
    record = recorder.records[0]
    assert record["stage"] == "review"
    assert (record["from_role"], record["to_role"]) == ("engineer", "reviewer")
    assert record["status"] == "completed"
    assert record["error_code"] is None
    assert record["payload"]["passed"] is True
    assert record["payload"]["blocked"] is False
    assert record["payload"]["structure_ok"] is True
    assert set(record["payload"]["counts"]) == {"critical", "high", "medium", "low"}
    assert isinstance(record["duration_ms"], int) and record["duration_ms"] >= 0
    # 交接只存摘要，绝不落产物 HTML。
    assert _VALID_HTML[:20] not in json.dumps(record["payload"], ensure_ascii=False)


async def test_review_records_failed_handoff_for_incomplete_structure(monkeypatch):
    """结构不完整：review 记录 failed，错误码复用 STUDIO_ARTIFACT_INVALID。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    report = await orchestrator.review("<div>缺少文档结构</div>")

    assert report is not None
    assert report["passed"] is False
    assert report["structure_ok"] is False
    assert report["error_code"] == error_codes.STUDIO_ARTIFACT_INVALID
    assert recorder.records[0]["status"] == "failed"
    assert recorder.records[0]["error_code"] == error_codes.STUDIO_ARTIFACT_INVALID
    assert recorder.records[0]["payload"]["structure_ok"] is False


async def test_review_records_blocking_finding_as_failed(monkeypatch):
    """安全扫描出现阻断级发现：review 记录 failed，仍不抛错、不阻断生成。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    report = await orchestrator.review(_BLOCKED_HTML)

    assert report is not None
    assert report["structure_ok"] is True
    assert report["blocked"] is True
    assert report["passed"] is False
    assert report["counts"]["high"] >= 1
    assert recorder.records[0]["status"] == "failed"
    assert recorder.records[0]["payload"]["blocked"] is True


async def test_review_is_switch_gated(monkeypatch):
    """开关关闭：不扫描、不写交接记录，调用方拿到 None。"""
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)

    recorder = _RecordingHandoffs()
    orchestrator = agent_orchestrator.AgentOrchestrator(
        _RecordingProvider(), handoffs=recorder
    )

    assert await orchestrator.review(_VALID_HTML) is None
    assert recorder.records == []


def test_resolve_stage_role_follows_mention_capability(monkeypatch):
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    assert agent_orchestrator.resolve_stage_role("plan", "@pm 需求") is None

    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")
    assert agent_orchestrator.resolve_stage_role("plan", "@pm 需求").key == "product_manager"
    assert agent_orchestrator.resolve_stage_role("plan", "普通需求").key == "team_leader"
    # 不支持该阶段的角色不影响默认绑定；非法角色在终端侧按未接管处理。
    assert agent_orchestrator.resolve_stage_role("outline", "@pm 需求").key == "architect"
    assert agent_orchestrator.resolve_stage_role("plan", "@nobody 需求").key == "team_leader"


def test_assignment_for_requirement_is_switch_gated(monkeypatch):
    monkeypatch.delenv(agent_orchestrator.MULTI_AGENT_FLAG, raising=False)
    assert agent_orchestrator.assignment_for_requirement("@pm 需求") is None

    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")
    assert agent_orchestrator.assignment_for_requirement("普通需求") is None
    assert agent_orchestrator.assignment_for_requirement("@分析 需求") is None
    assert agent_orchestrator.assignment_for_requirement("@data_analyst 分析数据") == {
        "role": "data_analyst",
        "label": "Data Analyst",
        "mention": "@data_analyst",
        "stages": ["plan"],
    }

