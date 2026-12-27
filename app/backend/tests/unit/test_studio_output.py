"""后端-单元-01 至 04：services/studio_output.py 的输出边界。

纯函数与实例方法，不连接数据库、不发网络请求。
"""
import pytest

from core import error_codes
from core.exceptions import AppError
from services import aihub, studio_output

HYDRATION_REQ = "一个记录每日饮水量的追踪器，带进度环"


def test_get_provider_requires_explicit_config(monkeypatch):
    """没有注入、也没有 APP_PROVIDER 时必须报错，不静默退回假实现。"""
    original = studio_output._provider
    monkeypatch.delenv("APP_PROVIDER", raising=False)
    try:
        studio_output._provider = None
        with pytest.raises(AppError) as exc_info:
            studio_output.get_provider()
        assert exc_info.value.code == error_codes.PROVIDER_CONFIG_MISSING
    finally:
        studio_output._provider = original


def test_get_provider_rejects_invalid_config(monkeypatch):
    original = studio_output._provider
    monkeypatch.setenv("APP_PROVIDER", "fake")
    try:
        studio_output._provider = None
        with pytest.raises(AppError) as exc_info:
            studio_output.get_provider()
        assert exc_info.value.code == error_codes.PROVIDER_CONFIG_INVALID
    finally:
        studio_output._provider = original


def test_get_provider_selects_by_config(monkeypatch):
    original = studio_output._provider
    try:
        studio_output._provider = None
        monkeypatch.setenv("APP_PROVIDER", "mock")
        assert isinstance(studio_output.get_provider(), studio_output.MockOutputProvider)
        monkeypatch.setenv("APP_PROVIDER", "real")
        assert isinstance(studio_output.get_provider(), studio_output.RealOutputProvider)
    finally:
        studio_output._provider = original


def test_get_provider_prefers_injection(monkeypatch):
    original = studio_output._provider
    monkeypatch.setenv("APP_PROVIDER", "real")
    try:
        class FakeProvider:
            pass

        studio_output._provider = FakeProvider()
        assert studio_output.get_provider() is studio_output._provider
        assert not isinstance(studio_output.get_provider(), studio_output.MockOutputProvider)
    finally:
        studio_output._provider = original


async def test_mock_provider_example_plan_outline():
    provider = studio_output.MockOutputProvider()

    plan = await provider.plan(HYDRATION_REQ)
    assert plan["summary"] == "做一个带进度环的每日饮水追踪器"
    assert {step["title"] for step in plan["steps"]} == {"搭建进度环", "杯量快捷记录", "今日记录"}

    outline = await provider.outline(HYDRATION_REQ, plan)
    assert outline["title"] == "每日饮水追踪器"
    assert [section["name"] for section in outline["sections"]] == ["进度概览", "快捷记录", "今日记录"]


async def test_mock_provider_generic_plan_outline():
    provider = studio_output.MockOutputProvider()

    plan = await provider.plan("做个完全无关的东西")
    assert plan["summary"] == "演示通用可交互原型"

    outline = await provider.outline("做个完全无关的东西", plan)
    assert outline["title"] == "原型预览"


async def test_mock_provider_deepcopy_isolation():
    provider = studio_output.MockOutputProvider()

    plan1 = await provider.plan(HYDRATION_REQ)
    plan1["summary"] = "MUTATED"
    plan1["steps"][0]["title"] = "MUTATED"

    plan1_again = await provider.plan(HYDRATION_REQ)
    assert plan1_again["summary"] == "做一个带进度环的每日饮水追踪器"
    assert plan1_again["steps"][0]["title"] == "搭建进度环"
    assert plan1_again is not plan1


async def test_artifact_returns_example_html():
    provider = studio_output.MockOutputProvider()
    html = await provider.artifact(HYDRATION_REQ, {}, {})
    assert "<!DOCTYPE html>" in html
    assert "<body" in html
    assert "</html>" in html
    assert "每日饮水追踪器" in html


def test_resolve_model_follows_active_user_provider(monkeypatch):
    original = studio_output._provider
    monkeypatch.setenv("APP_PROVIDER", "real")
    studio_output._provider = None
    try:
        assert studio_output.resolve_model(None) == "mock-fixed-v1"

        provider = aihub.ProviderConfig(
            name="user_custom",
            base_url="https://api.example/v1",
            api_key="sk-secret",
            model="user-model",
        )
        token = aihub.set_user_provider(provider)
        try:
            assert studio_output.resolve_model("1") == "user-model"
            assert isinstance(studio_output.get_provider(), studio_output.RealOutputProvider)
        finally:
            aihub.reset_user_provider(token)
    finally:
        studio_output._provider = original


def _patch_ai(monkeypatch, calls):
    async def fake_plan(requirement, **kwargs):
        calls.append(("plan", requirement, kwargs))
        return {"summary": "计划"}

    async def fake_outline(requirement, plan, **kwargs):
        calls.append(("outline", requirement, kwargs))
        return {"title": "结构"}

    async def fake_artifact(requirement, plan, outline, **kwargs):
        calls.append(("artifact", requirement, kwargs))
        return "<html></html>"

    monkeypatch.setattr(studio_output.studio_ai, "generate_plan", fake_plan)
    monkeypatch.setattr(studio_output.studio_ai, "generate_outline", fake_outline)
    monkeypatch.setattr(studio_output.studio_ai, "generate_artifact", fake_artifact)


async def test_real_output_provider_never_short_circuits_example(monkeypatch):
    """已配置用户 API 后，即使命中示例文本也必须真实调用。"""
    calls = []
    _patch_ai(monkeypatch, calls)
    provider = studio_output.RealOutputProvider()

    plan = await provider.plan(HYDRATION_REQ)
    assert plan == {"summary": "计划"}
    assert await provider.outline(HYDRATION_REQ, plan) == {"title": "结构"}
    assert await provider.artifact(HYDRATION_REQ, plan, {}) == "<html></html>"
    assert [c[0] for c in calls] == ["plan", "outline", "artifact"]


async def test_real_output_provider_delegates(monkeypatch):
    calls = []
    _patch_ai(monkeypatch, calls)
    provider = studio_output.RealOutputProvider()

    assert await provider.plan("做个完全无关的东西", project_name="x", profile=None) == {"summary": "计划"}
    assert await provider.outline("做个完全无关的东西", {}, profile=None) == {"title": "结构"}
    assert await provider.artifact("做个完全无关的东西", {}, {}, profile=None) == "<html></html>"
    assert [c[0] for c in calls] == ["plan", "outline", "artifact"]


async def test_real_output_provider_only_forwards_context_when_present(monkeypatch):
    """Phase 11：无上下文时参数形状不变；有上下文时只多出一个关键字。"""
    calls = []
    _patch_ai(monkeypatch, calls)
    provider = studio_output.RealOutputProvider()

    await provider.plan("做个完全无关的东西", project_name="x", profile=None)
    assert calls[-1][2] == {"project_name": "x", "context": "", "profile": None}

    await provider.plan(
        "做个完全无关的东西", context="工具注入", profile=None, project_context="长期说明"
    )
    assert calls[-1][2] == {
        "project_name": "",
        "context": "工具注入",
        "profile": None,
        "project_context": "长期说明",
    }

    await provider.outline("做个完全无关的东西", {}, profile=None)
    assert "project_context" not in calls[-1][2]

    await provider.outline("做个完全无关的东西", {}, profile=None, project_context="长期说明")
    assert calls[-1][2] == {"profile": None, "project_context": "长期说明"}

    await provider.artifact("做个完全无关的东西", {}, {}, profile=None)
    assert "project_context" not in calls[-1][2]

    await provider.artifact(
        "做个完全无关的东西", {}, {}, profile=None, context="续写", project_context="长期说明"
    )
    assert calls[-1][2]["project_context"] == "长期说明"


async def test_real_output_provider_keeps_parent_html_with_change_context(monkeypatch):
    """分层上下文存在时，父 HTML 不能被清空：整页重做必须看到旧页面。"""
    calls = []
    _patch_ai(monkeypatch, calls)
    provider = studio_output.RealOutputProvider()

    await provider.artifact(
        "修复棋子对齐",
        {},
        {},
        profile=None,
        context="<html>父版本</html>",
        change_context="【L0 本次变更（必保）】",
    )
    kwargs = calls[-1][2]
    assert kwargs["context"] == "<html>父版本</html>"
    assert kwargs["change_context"] == "【L0 本次变更（必保）】"