"""Phase 5 ②③：编排器开关、单 Agent 等价性与交接记录。"""
from typing import Any, Dict, List

import pytest

from core import error_codes
from core.exceptions import AppError
from services import agent_orchestrator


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

