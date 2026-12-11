"""确定性输出边界。

无用户自选 AI 配置时返回示例驱动的预置输出（见 studio_examples），即模板；
请求内已激活用户配置时始终调用真实模型，即使输入命中示例文本也不再短路。

三个阶段（plan/outline/artifact）保持同一响应形状，前端与存储层无需感知底层是
mock 还是真实模型。
"""

from copy import deepcopy
from typing import Optional, Protocol

from services import ai_usage, aihub, studio_ai
from services.studio_examples import fixture as example_fixture

# 向后兼容的公开出口：历史调用方（测试、宿主注入）依赖 studio_output.fixture。
fixture = example_fixture


def _ai_enabled() -> bool:
    """当前请求是否已配置用户自选 AI：只有用户自己的 key 才算启用。"""
    return aihub.current_user_provider() is not None


class OutputProvider(Protocol):  # pragma: no cover - 类型协议，无运行时逻辑
    async def plan(self, requirement: str, **kwargs) -> dict: ...  # pragma: no cover
    async def outline(self, requirement: str, plan: dict, **kwargs) -> dict: ...  # pragma: no cover
    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs) -> str: ...  # pragma: no cover


class MockOutputProvider:
    """示例驱动的确定性输出，命中示例返回对应示范网页，否则返回通用演示页。"""

    @staticmethod
    def _record_call() -> None:
        """模拟调用没有 token usage：显式记录一次空用量，绝不伪造数字。"""
        ai_usage.record_usage(None, provider="mock")

    async def plan(self, requirement: str, **kwargs) -> dict:
        self._record_call()
        return deepcopy(example_fixture(requirement)["plan"])

    async def outline(self, requirement: str, plan: dict, **kwargs) -> dict:
        self._record_call()
        return deepcopy(example_fixture(requirement)["outline"])

    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs) -> str:
        self._record_call()
        return example_fixture(requirement)["html"]


class RealOutputProvider:
    """真实模型输出：始终委托 studio_ai 生成，不再短路示例模板。"""

    async def plan(self, requirement: str, **kwargs) -> dict:
        change_context = kwargs.get("change_context")
        plan_kwargs = {
            "project_name": kwargs.get("project_name", ""),
            "context": "" if change_context else (kwargs.get("tools_context") or kwargs.get("context", "")),
            "profile": kwargs.get("profile"),
        }
        if kwargs.get("project_context") and not change_context:
            plan_kwargs["project_context"] = kwargs["project_context"]
        if change_context:
            plan_kwargs["change_context"] = change_context
        return await studio_ai.generate_plan(requirement, **plan_kwargs)

    async def outline(self, requirement: str, plan: dict, **kwargs) -> dict:
        change_context = kwargs.get("change_context")
        extra = {}
        if kwargs.get("tools_context") and not change_context:
            extra["tools_context"] = kwargs["tools_context"]
        if kwargs.get("project_context") and not change_context:
            extra["project_context"] = kwargs["project_context"]
        if change_context:
            extra["change_context"] = change_context
        return await studio_ai.generate_outline(
            requirement, plan, profile=kwargs.get("profile"), **extra
        )

    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs) -> str:
        change_context = kwargs.get("change_context")
        extra = {}
        if kwargs.get("tools_context") and not change_context:
            extra["tools_context"] = kwargs["tools_context"]
        if kwargs.get("project_context") and not change_context:
            extra["project_context"] = kwargs["project_context"]
        if change_context:
            extra["change_context"] = change_context
        return await studio_ai.generate_artifact(
            requirement,
            plan,
            outline,
            profile=kwargs.get("profile"),
            context=None if change_context else kwargs.get("context"),
            **extra,
        )


_provider: Optional[OutputProvider] = None


def get_provider() -> OutputProvider:
    """返回当前 Provider：注入优先；否则按当前请求是否配置了用户 AI 动态选择。

    用户自选接入通过 ContextVar 生效，因此不能把 Mock 实例永久缓存，
    否则配置后同一进程内仍会继续用模拟输出。
    """
    if _provider is not None:
        return _provider
    return RealOutputProvider() if _ai_enabled() else MockOutputProvider()


def resolve_model(profile=None) -> str:
    provider = aihub.current_user_provider()
    return provider.model if provider is not None else "mock-fixed-v1"
