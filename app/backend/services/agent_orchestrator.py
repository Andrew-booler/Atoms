"""多 Agent 编排器（Phase 5 ②③）。

在既有 plan → outline → artifact 流水线上加一层「角色路由」与可选交接记录：

- ``APP_MULTI_AGENT_ENABLED`` 关闭（默认）时，所有调用原样直达 provider，
  不读取角色注册表、不写任何新表，与单 Agent 行为完全等价。
- 开启时，每个阶段绑定一个角色（Team Leader / Architect / Engineer），
  以 ``agent_role`` 关键字告知 provider，并在阶段边界写入一条交接记录
  （成功与失败都写，含产物摘要、错误码与耗时）。

之所以默认关闭：Phase 5 属增量能力，生产端当前暂停推进，默认关闭可保证
升级后响应形状、调用次数与数据库写入完全不变，出问题只需回滚环境变量。
"""

import logging
import os
import time
from typing import Any, Callable, Dict, Optional

from core import error_codes
from core.exceptions import AppError
from services import agent_handoffs, agent_roles, change_context, generation_tools
from services.agent_roles import AgentRole

logger = logging.getLogger(__name__)

MULTI_AGENT_FLAG = "APP_MULTI_AGENT_ENABLED"

#: 生成阶段顺序；交接记录的 from_role 取自前一阶段绑定的角色。
PIPELINE_STAGES = ("plan", "outline", "artifact")

#: 未包装成 AppError 的异常统一映射到对应阶段的业务错误码，与路由对外返回一致。
_STAGE_FAILURE_CODES = {
    "plan": error_codes.STUDIO_PLAN_FAILED,
    "outline": error_codes.STUDIO_OUTLINE_FAILED,
    "artifact": error_codes.STUDIO_ARTIFACT_FAILED,
}


def _env_enabled(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def is_multi_agent_enabled() -> bool:
    """是否启用多 Agent 编排（默认关闭，等价于现有单 Agent 行为）。"""
    return _env_enabled(MULTI_AGENT_FLAG, False)


def stage_role(stage: str) -> Optional[AgentRole]:
    """当前开关下的阶段角色；关闭时直接返回 None，不读取角色注册表。"""
    if not is_multi_agent_enabled():
        return None
    return agent_roles.role_for_stage(stage)


def summarize_payload(stage: str, result: Any) -> Dict[str, Any]:
    """生成可审计的产物摘要，绝不保存完整 HTML 或模型原文。"""
    if stage == "artifact":
        html = result if isinstance(result, str) else ""
        return {"bytes": len(html.encode("utf-8"))}
    if isinstance(result, dict):
        if stage == "plan":
            return {
                "summary": str(result.get("summary") or "")[:200],
                "steps": len(result.get("steps") or []),
                "files": len(result.get("files") or []),
            }
        if stage == "outline":
            return {
                "title": str(result.get("title") or "")[:120],
                "sections": len(result.get("sections") or []),
                "interactions": len(result.get("interactions") or []),
            }
    return {}


class AgentOrchestrator:
    """按阶段路由到 Agent 角色的薄编排层。

    ``provider`` 需实现 plan/outline/artifact 三个方法；编排器不改变它们的
    返回值形状与异常语义，只负责角色解析、角色参数注入与交接记录。
    """

    def __init__(
        self,
        provider: Any,
        *,
        enabled: Optional[bool] = None,
        handoffs: Optional[agent_handoffs.HandoffRecorder] = None,
        tool_context: Optional[generation_tools.GenerationToolContext] = None,
        project_context: Any = None,
    ):
        self.provider = provider
        self.enabled = is_multi_agent_enabled() if enabled is None else enabled
        # 关闭时强制丢弃记录器，从入口保证「开关关闭 → 零写入」。
        self.handoffs = handoffs if self.enabled else None
        # 工具上下文只在多 Agent 开关打开时注入；关闭时该字段不参与任何调用。
        self.tool_context = tool_context if self.enabled else None
        # Phase 11 上下文由路由在开关打开时才创建；None 表示零额外查询。
        self.project_context = project_context
        # Phase 18：最近一次 ChangeContext manifest，供路由在同一事务内落库。
        self.last_context_manifest: Optional[Dict[str, Any]] = None

    def role_for_stage(self, stage: str) -> Optional[AgentRole]:
        if not self.enabled:
            return None
        return agent_roles.role_for_stage(stage)

    def _previous_role(self, stage: str) -> Optional[AgentRole]:
        index = PIPELINE_STAGES.index(stage)
        if index == 0:
            return None
        return agent_roles.role_for_stage(PIPELINE_STAGES[index - 1])

    async def _run(
        self,
        stage: str,
        factory: Callable[[dict], Any],
        *,
        query: str = "",
        change_inputs: Optional[Dict[str, Any]] = None,
    ) -> Any:
        self.last_context_manifest = None
        extra: Dict[str, Any] = {}
        if self.project_context is not None:
            try:
                context_result = await self.project_context.collect(query)
                if context_result.text:
                    extra["project_context"] = context_result.text
            except Exception:  # noqa: BLE001 - 上下文失败不得阻断生成
                logger.warning("构建项目上下文失败，已降级继续生成：stage=%s", stage, exc_info=True)

        if change_inputs is not None:
            built = change_context.build_change_context(
                stage=stage,
                requirement=query,
                project_context_text=extra.get("project_context", ""),
                tools_context_text="",
                **change_inputs,
            )
            extra["change_context"] = built.text
            self.last_context_manifest = built.manifest

        if not self.enabled:
            # 开关关闭时 extra 恒为空，参数与既有单 Agent 路径逐字一致。
            return await factory(extra)

        role = agent_roles.role_for_stage(stage)
        if role is None:
            raise AppError(error_codes.AGENT_ROLE_UNKNOWN, details={"stage": stage})

        started = time.monotonic()
        previous = self._previous_role(stage)
        tool_result = None
        tools_context = None
        if self.tool_context is not None:
            tool_result = await self.tool_context.collect(stage)
            tools_context = tool_result.text
            if tool_result.error_code:
                await self._record(
                    stage=stage,
                    from_role=previous.key if previous else None,
                    to_role=role.key,
                    status=agent_handoffs.STATUS_FAILED,
                    payload={"tool": tool_result.tool, "reason": tool_result.reason},
                    error_code=tool_result.error_code,
                    duration_ms=0,
                )

        params: Dict[str, Any] = {"agent_role": role.key, **extra}
        if tools_context:
            params["tools_context"] = tools_context
        if change_inputs is not None:
            built = change_context.build_change_context(
                stage=stage,
                requirement=query,
                project_context_text=extra.get("project_context", ""),
                tools_context_text=tools_context or "",
                **change_inputs,
            )
            params["change_context"] = built.text
            self.last_context_manifest = built.manifest
        try:
            result = await factory(params)
        except Exception as exc:
            await self._record(
                stage=stage,
                from_role=previous.key if previous else None,
                to_role=role.key,
                status=agent_handoffs.STATUS_FAILED,
                payload={"reason": type(exc).__name__},
                error_code=getattr(exc, "code", None) or _STAGE_FAILURE_CODES.get(stage),
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            raise
        await self._record(
            stage=stage,
            from_role=previous.key if previous else None,
            to_role=role.key,
            status=agent_handoffs.STATUS_COMPLETED,
            payload=summarize_payload(stage, result),
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return result

    async def _record(self, **fields: Any) -> None:
        if self.handoffs is None:
            return
        try:
            await self.handoffs.record(**fields)
        except Exception:  # noqa: BLE001 - 记录失败不影响业务结果
            logger.warning("写入多 Agent 交接记录失败：%s", fields.get("stage"), exc_info=True)

    async def plan(
        self, requirement: str, change_inputs: Optional[Dict[str, Any]] = None, **kwargs: Any
    ) -> Any:
        return await self._run(
            "plan",
            lambda role: self.provider.plan(requirement, **kwargs, **role),
            query=requirement,
            change_inputs=change_inputs,
        )

    async def outline(
        self,
        requirement: str,
        plan: dict,
        change_inputs: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        return await self._run(
            "outline",
            lambda role: self.provider.outline(requirement, plan, **kwargs, **role),
            query=requirement,
            change_inputs=change_inputs,
        )

    async def artifact(
        self,
        requirement: str,
        plan: dict,
        outline: dict,
        change_inputs: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        return await self._run(
            "artifact",
            lambda role: self.provider.artifact(requirement, plan, outline, **kwargs, **role),
            query=requirement,
            change_inputs=change_inputs,
        )

    async def outline_patch(
        self,
        requirement: str,
        parent_outline: dict,
        change_inputs: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        return await self._run(
            "outline",
            lambda role: self.provider.outline_patch(requirement, parent_outline, **kwargs, **role),
            query=requirement,
            change_inputs=change_inputs,
        )

    async def section_patch(
        self,
        requirement: str,
        plan: dict,
        outline: dict,
        operations: list,
        affected_html: str,
        design_tokens: str,
        change_inputs: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> Any:
        return await self._run(
            "artifact",
            lambda role: self.provider.section_patch(
                requirement,
                plan,
                outline,
                operations,
                affected_html,
                design_tokens,
                **kwargs,
                **role,
            ),
            query=requirement,
            change_inputs=change_inputs,
        )

    async def confirm_feature_removal(
        self,
        requirement: str,
        removed: list,
        retained: list,
        **kwargs: Any,
    ) -> Optional[Dict[str, Any]]:
        """功能契约确认：辅助调用，不计入阶段交接，失败只降级不阻断生成。"""
        confirm = getattr(self.provider, "confirm_feature_removal", None)
        if confirm is None:
            return None
        try:
            return await confirm(requirement, removed, retained, **kwargs)
        except Exception:  # noqa: BLE001 - 确认失败按 flagged 记录
            logger.warning("功能契约确认调用失败，已降级记录", exc_info=True)
            return None
