"""确定性输出边界。

输出提供者由 ``APP_PROVIDER`` 显式选择：``real`` 走真实模型，``mock`` 走示例驱动的
预置输出（见 studio_examples）。缺失或非法配置会直接报错，不静默退化成假模型。

三个阶段（plan/outline/artifact）保持同一响应形状，前端与存储层无需感知底层是
mock 还是真实模型。
"""

import json
from copy import deepcopy
from html import escape
from typing import Optional, Protocol

from core import provider_config
from services import agent_prompts, ai_call_archive, ai_usage, aihub, artifact_patching, studio_ai
from services.studio_examples import fixture as example_fixture

# 向后兼容的公开出口：历史调用方（测试、宿主注入）依赖 studio_output.fixture。
fixture = example_fixture


def _role_instruction(kwargs: dict, stage: str) -> Optional[str]:
    """按编排器下发的 ``agent_role`` 取角色指令；开关关闭时返回 None。"""
    role_key = kwargs.get("agent_role")
    if not role_key:
        return None
    return agent_prompts.instruction_for(str(role_key), stage) or None


class OutputProvider(Protocol):  # pragma: no cover - 类型协议，无运行时逻辑
    async def plan(self, requirement: str, **kwargs) -> dict: ...  # pragma: no cover
    async def questions(self, requirement: str, **kwargs) -> dict: ...  # pragma: no cover
    async def outline(self, requirement: str, plan: dict, **kwargs) -> dict: ...  # pragma: no cover
    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs) -> str: ...  # pragma: no cover
    async def outline_patch(self, requirement: str, parent_outline: dict, **kwargs) -> dict: ...  # pragma: no cover
    async def assertions(self, requirement: str, **kwargs) -> list: ...  # pragma: no cover
    async def repair_patch(self, requirement: str, **kwargs) -> dict: ...  # pragma: no cover
    async def section_patch(self, requirement: str, plan: dict, outline: dict, operations: list, affected_html: str, design_tokens: str, **kwargs) -> str: ...  # pragma: no cover
    async def confirm_feature_removal(self, requirement: str, removed: list, retained: list, **kwargs) -> dict: ...  # pragma: no cover


class MockOutputProvider:
    """示例驱动的确定性输出，命中示例返回对应示范网页，否则返回通用演示页。"""

    #: 模拟模型的固定名，构建响应与留档共用，避免两处口径漂移。
    MOCK_MODEL = "mock-fixed-v1"

    @staticmethod
    def _record_call(
        input_text: Optional[str] = None, output_text: Optional[str] = None
    ) -> None:
        """模拟调用没有 token usage：显式记录一次空用量，绝不伪造数字。

        调用留档同样按真实形态记一行（provider/model 固定，token 为 NULL），
        输入输出只给原始文本，摘要/哈希/截断与全文开关由 services.ai_call_archive 决定。
        """
        ai_usage.record_usage(None, provider="mock")
        ai_call_archive.record_call(
            provider="mock",
            model=MockOutputProvider.MOCK_MODEL,
            duration_ms=0,
            input_text=input_text,
            output_text=output_text,
        )

    async def plan(self, requirement: str, **kwargs) -> dict:
        plan = deepcopy(example_fixture(requirement)["plan"])
        self._record_call(
            input_text=requirement, output_text=json.dumps(plan, ensure_ascii=False)
        )
        return plan

    async def questions(self, requirement: str, **kwargs) -> dict:
        """模拟澄清：固定两问，让问题卡闭环可在无真实模型时验收。"""
        self._record_call(input_text=requirement)
        return {
            "questions": [
                {
                    "id": "audience",
                    "prompt": "这个原型主要给谁使用？",
                    "options": ["个人", "团队"],
                },
                {
                    "id": "scope",
                    "prompt": "首版必须包含哪些核心功能？",
                    "options": [],
                },
            ]
        }

    async def outline(self, requirement: str, plan: dict, **kwargs) -> dict:
        outline = deepcopy(example_fixture(requirement)["outline"])
        self._record_call(
            input_text=requirement, output_text=json.dumps(outline, ensure_ascii=False)
        )
        return outline

    async def artifact(self, requirement: str, plan: dict, outline: dict, **kwargs) -> str:
        html = example_fixture(requirement)["html"]
        self._record_call(input_text=requirement, output_text=html)
        return html

    async def outline_patch(self, requirement: str, parent_outline: dict, **kwargs) -> dict:
        self._record_call(input_text=requirement)
        parent = artifact_patching.ensure_outline_keys(parent_outline)
        first = parent["sections"][0]
        updated = deepcopy(first)
        updated["name"] = f"{updated['name']}（已更新）"
        return {
            "operations": [
                {
                    "op": "update",
                    "key": first["key"],
                    "section": updated,
                    "reason": "mock revision",
                }
            ]
        }

    async def assertions(self, requirement: str, **kwargs) -> list:
        """模拟 provider 不伪造断言：返回空列表，由确定性规则决定是否可验收。"""
        self._record_call(input_text=requirement)
        return []

    async def repair_patch(self, requirement: str, **kwargs) -> dict:
        """模拟 provider 不伪造补丁：返回空对象，由调用方回退整页重做。"""
        self._record_call(input_text=requirement)
        return {}

    async def section_patch(
        self,
        requirement: str,
        plan: dict,
        outline: dict,
        operations: list,
        affected_html: str,
        design_tokens: str,
        **kwargs,
    ) -> str:
        self._record_call(input_text=requirement)
        blocks = []
        for operation in operations:
            if operation.get("op") not in {"add", "update"}:
                continue
            key = str(operation.get("key") or "").strip()
            section = operation.get("section") or {}
            name = escape(str(section.get("name") or key))
            items = "".join(
                f"<li>{escape(str(block))}</li>" for block in section.get("blocks") or []
            )
            blocks.append(
                f"<!-- atoms:section id={key} -->\n"
                f"<section><h2>{name}</h2><ul>{items}</ul></section>\n"
                f"<!-- /atoms:section -->"
            )
        return "\n".join(blocks)

    async def confirm_feature_removal(
        self, requirement: str, removed: list, retained: list, **kwargs
    ) -> dict:
        """模拟确认：确定性判定需求是否明确要求删除，不消耗真实 token。"""
        self._record_call()
        labels = [str(item.get("label") or "") for item in removed if isinstance(item, dict)]
        text = (requirement or "").lower()
        words = ("删除", "移除", "去掉", "删掉", "remove", "delete")
        intended = any(word in text for word in words) and any(
            label and label.lower() in text for label in labels
        )
        return {
            "removal_intended": intended,
            "reason": "mock: 需求已明确要求删除" if intended else "mock: 需求未明确要求删除",
            "model": "mock-fixed-v1",
        }


class RealOutputProvider:
    """真实模型输出：始终委托 studio_ai 生成，不再短路示例模板。"""

    async def plan(self, requirement: str, **kwargs) -> dict:
        change_context = kwargs.get("change_context")
        plan_kwargs = {
            "project_name": kwargs.get("project_name", ""),
            "context": "" if change_context else (kwargs.get("tools_context") or kwargs.get("context", "")),
            "profile": kwargs.get("profile"),
        }
        role_instruction = _role_instruction(kwargs, "plan")
        if role_instruction:
            plan_kwargs["role_instruction"] = role_instruction
        if kwargs.get("project_context") and not change_context:
            plan_kwargs["project_context"] = kwargs["project_context"]
        if change_context:
            plan_kwargs["change_context"] = change_context
        return await studio_ai.generate_plan(requirement, **plan_kwargs)

    async def questions(self, requirement: str, **kwargs) -> dict:
        extra = {}
        role_instruction = _role_instruction(kwargs, "plan")
        if role_instruction:
            extra["role_instruction"] = role_instruction
        return await studio_ai.generate_questions(
            requirement, profile=kwargs.get("profile"), **extra
        )

    async def outline(self, requirement: str, plan: dict, **kwargs) -> dict:
        change_context = kwargs.get("change_context")
        extra = {}
        if kwargs.get("tools_context") and not change_context:
            extra["tools_context"] = kwargs["tools_context"]
        if kwargs.get("project_context") and not change_context:
            extra["project_context"] = kwargs["project_context"]
        if change_context:
            extra["change_context"] = change_context
        role_instruction = _role_instruction(kwargs, "outline")
        if role_instruction:
            extra["role_instruction"] = role_instruction
        if kwargs.get("artifact_contract") is not None:
            extra["artifact_contract"] = kwargs["artifact_contract"]
        return await studio_ai.generate_outline(
            requirement,
            plan,
            profile=kwargs.get("profile"),
            **extra,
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
        role_instruction = _role_instruction(kwargs, "artifact")
        if role_instruction:
            extra["role_instruction"] = role_instruction
        if kwargs.get("artifact_contract") is not None:
            extra["artifact_contract"] = kwargs["artifact_contract"]
        return await studio_ai.generate_artifact(
            requirement,
            plan,
            outline,
            profile=kwargs.get("profile"),
            # 分层上下文只带相关分节；父页面本身仍须进入提示词，
            # 不能因为存在 change_context 就把 context 清空。
            context=kwargs.get("context"),
            **extra,
        )

    async def outline_patch(self, requirement: str, parent_outline: dict, **kwargs) -> dict:
        change_context = kwargs.get("change_context")
        extra = {}
        role_instruction = _role_instruction(kwargs, "outline")
        if role_instruction:
            extra["role_instruction"] = role_instruction
        return await studio_ai.generate_outline_patch(
            requirement,
            parent_outline,
            revision_note=kwargs.get("revision_note", ""),
            profile=kwargs.get("profile"),
            change_context=change_context,
            strict_keys=bool(kwargs.get("strict_keys")),
            failure_reason=str(kwargs.get("failure_reason") or ""),
            **extra,
        )

    async def section_patch(
        self,
        requirement: str,
        plan: dict,
        outline: dict,
        operations: list,
        affected_html: str,
        design_tokens: str,
        **kwargs,
    ) -> str:
        extra = {}
        role_instruction = _role_instruction(kwargs, "artifact")
        if role_instruction:
            extra["role_instruction"] = role_instruction
        return await studio_ai.generate_section_patch(
            requirement,
            plan,
            outline,
            operations,
            affected_html,
            design_tokens,
            profile=kwargs.get("profile"),
            change_context=kwargs.get("change_context"),
            parent_html=kwargs.get("parent_html"),
            **extra,
        )

    async def confirm_feature_removal(
        self, requirement: str, removed: list, retained: list, **kwargs
    ) -> dict:
        return await studio_ai.generate_feature_removal_confirmation(
            requirement,
            removed,
            retained,
            profile=kwargs.get("profile"),
        )

    async def assertions(self, requirement: str, **kwargs) -> list:
        return await studio_ai.generate_assertions(
            requirement,
            revision_note=kwargs.get("revision_note") or "",
            parent_features=kwargs.get("parent_features") or [],
            outline=kwargs.get("outline"),
            profile=kwargs.get("profile"),
        )

    async def repair_patch(self, requirement: str, **kwargs) -> dict:
        role_instruction = _role_instruction(kwargs, "repair")
        extra = {}
        if role_instruction:
            extra["role_instruction"] = role_instruction
        return await studio_ai.generate_repair_patch(
            requirement,
            target=kwargs.get("target") or "style",
            failed=kwargs.get("failed") or [],
            parent_block=kwargs.get("parent_block") or "",
            revision_note=kwargs.get("revision_note") or "",
            allowed_scope=kwargs.get("allowed_scope") or "",
            plan_reason=kwargs.get("plan_reason") or "",
            selectors=kwargs.get("selectors") or [],
            section_key=kwargs.get("section_key") or "",
            block_index=kwargs.get("block_index"),
            block_id=kwargs.get("block_id") or "",
            profile=kwargs.get("profile"),
            **extra,
        )


_provider: Optional[OutputProvider] = None


def get_provider() -> OutputProvider:
    """返回当前 Provider：注入优先；否则严格按 ``APP_PROVIDER`` 配置选择。

    - 测试宿主通过 ``_provider`` 注入假实现，走与生产相同的 Provider 接口；
    - 未注入时读 ``APP_PROVIDER``：``mock`` → 假实现，``real`` → 真实模型；
    - 配置缺失或非法抛 AppError，**禁止**按"是否配置了用户 AI"静默退化成假模型。
    """
    if _provider is not None:
        return _provider
    if provider_config.resolve_provider_kind() == provider_config.PROVIDER_MOCK:
        return MockOutputProvider()
    return RealOutputProvider()


def resolve_model(profile=None) -> str:
    provider = aihub.current_user_provider()
    return provider.model if provider is not None else "mock-fixed-v1"
