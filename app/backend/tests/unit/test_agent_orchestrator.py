"""Phase 5 ②：编排器开关与单 Agent 等价性。"""
from typing import Any, Dict, List

import pytest

from services import agent_orchestrator


class _RecordingProvider:
    """记录每次调用方法与参数，返回固定占位结果。"""

    def __init__(self):
        self.calls: List[Dict[str, Any]] = []

    async def plan(self, requirement: str, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"method": "plan", "requirement": requirement, **kwargs})
        return {"summary": "plan"}

    async def outline(self, requirement: str, plan: dict, **kwargs: Any) -> Dict[str, Any]:
        self.calls.append({"method": "outline", "requirement": requirement, "plan": plan, **kwargs})
        return {"title": "outline"}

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
    """编排器不吞异常：provider 抛什么，调用方就收到什么（③ 再做交接失败记录）。"""
    monkeypatch.setenv(agent_orchestrator.MULTI_AGENT_FLAG, "true")

    class _BoomProvider(_RecordingProvider):
        async def plan(self, requirement: str, **kwargs: Any):
            raise RuntimeError("upstream boom")

    orchestrator = agent_orchestrator.AgentOrchestrator(_BoomProvider())

    with pytest.raises(RuntimeError, match="upstream boom"):
        await orchestrator.plan("需求", project_name="项目")
