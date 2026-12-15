"""多 Agent 编排器（Phase 5 ②③ + @mention 直接指派）。

在既有 plan → outline → artifact 流水线上加一层「角色路由」与可选交接记录：

- ``APP_MULTI_AGENT_ENABLED`` 关闭（默认）时，所有调用原样直达 provider，
  不读取角色注册表、不解析 ``@mention``、不写任何新表，与单 Agent 行为完全等价。
- 开启时，每个阶段绑定一个角色（plan→Team Leader、outline→Architect、
  artifact→Engineer）；输入中的 ``@角色`` 会接管该角色所支持的阶段，
  以 ``agent_role`` 关键字告知 provider，并在阶段边界写入一条交接记录
  （成功与失败都写，含产物摘要、错误码与耗时；指派时额外记录来源）。

之所以默认关闭：Phase 5 属增量能力，生产端当前暂停推进，默认关闭可保证
升级后响应形状、调用次数与数据库写入完全不变，出问题只需回滚环境变量。

产物生成后的 Reviewer 质检（本地结构校验 + 安全扫描）也由本类的 ``review``
统一触发：关闭时零扫描、零写入，开启时只写审计用的 ``review`` 交接记录。
"""

import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional

from core import error_codes
from core.exceptions import AppError, ValidationError
from services import (
    agent_handoffs,
    agent_roles,
    agent_tool_calling,
    change_context,
    generation_tools,
    question_card,
    reviewer_gate,
    studio_checkpoints,
)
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
    """当前开关下的默认阶段角色；关闭时直接返回 None，不读取角色注册表。"""
    if not is_multi_agent_enabled():
        return None
    return agent_roles.role_for_stage(stage)


def resolve_stage_role(stage: str, requirement: str = "") -> Optional[AgentRole]:
    """解析本阶段实际执行角色：``@mention`` 角色支持该阶段则接管，否则用默认绑定。

    供构建终端展示使用，未知别名按「不接管」处理；真正的合法性校验在
    编排器 ``_run`` 内完成并抛出统一业务异常。
    """
    default = stage_role(stage)
    if default is None or not requirement:
        return default
    for role in agent_roles.parse_mentions(requirement).roles:
        if stage in role.stages:
            return role
    return default


def assignment_for_requirement(requirement: str) -> Optional[Dict[str, Any]]:
    """提取消息 meta 用的指派摘要；开关关闭或无合法指派时返回 None。"""
    if not is_multi_agent_enabled():
        return None
    mentions = agent_roles.parse_mentions(requirement)
    role = mentions.primary
    if role is None:
        return None
    token = mentions.tokens[0] if mentions.tokens else role.key
    return {
        "role": role.key,
        "label": role.label,
        "mention": f"@{token}",
        "stages": [stage for stage in PIPELINE_STAGES if stage in role.stages],
    }


def _parse_mentions_or_raise(requirement: str) -> agent_roles.MentionParse:
    """解析 @mention；未注册角色按 Phase 16 错误契约返回 422。"""
    mentions = agent_roles.parse_mentions(requirement)
    if mentions.unknown:
        raise ValidationError(
            error_codes.AGENT_ROLE_UNKNOWN,
            details={
                "mentions": [f"@{token}" for token in mentions.unknown],
                "available": [role.key for role in agent_roles.list_roles()],
            },
        )
    return mentions


def _assignment_payload(
    role: Optional[AgentRole], default: Optional[AgentRole]
) -> Dict[str, Any]:
    """指派来源审计字段；未发生接管时为空，保持既有 payload 形状不变。"""
    if role is None or default is None or role.key == default.key:
        return {}
    return {
        "assigned_by": "mention",
        "assigned_role": role.key,
        "default_role": default.key,
    }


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
        checkpoints: Optional[studio_checkpoints.CheckpointStore] = None,
        tool_loop: Optional[agent_tool_calling.ToolLoopRunner] = None,
    ):
        self.provider = provider
        self.enabled = is_multi_agent_enabled() if enabled is None else enabled
        # 关闭时强制丢弃记录器，从入口保证「开关关闭 → 零写入」。
        self.handoffs = handoffs if self.enabled else None
        # 工具上下文只在多 Agent 开关打开时注入；关闭时该字段不参与任何调用。
        self.tool_context = tool_context if self.enabled else None
        # Phase 6 function-calling：独立于多 Agent 开关，由工具框架开关决定是否存在。
        self.tool_loop = tool_loop
        # Phase 11 上下文由路由在开关打开时才创建；None 表示零额外查询。
        self.project_context = project_context
        # Phase 5 checkpoint：独立开关，关闭时强制置 None，保证零读写。
        self.checkpoints = (
            checkpoints if studio_checkpoints.is_checkpoint_enabled() else None
        )
        # Phase 18：最近一次 ChangeContext manifest，供路由在同一事务内落库。
        self.last_context_manifest: Optional[Dict[str, Any]] = None

    def role_for_stage(self, stage: str) -> Optional[AgentRole]:
        if not self.enabled:
            return None
        return agent_roles.role_for_stage(stage)

    async def questions(self, requirement: str, **kwargs: Any) -> List[Dict[str, Any]]:
        """问题卡：由计划阶段角色向 provider 追问，开关关闭时零调用、零写入。

        问题卡不属于生成阶段边界，因此不写 ``agent_handoffs``；角色解析与
        ``@mention`` 校验与计划阶段一致（非法角色仍返回 422）。
        """
        if not self.enabled:
            return []
        provider_method = getattr(self.provider, "questions", None)
        if provider_method is None:
            return []
        mentions = _parse_mentions_or_raise(requirement)
        default_role = agent_roles.role_for_stage("plan")
        role = next(
            (item for item in mentions.roles if "plan" in item.stages), default_role
        )
        await self._begin_step("questions")
        try:
            raw = await provider_method(requirement, agent_role=role.key, **kwargs)
        except Exception as exc:
            await self._fail_step(
                "questions",
                error_code=getattr(exc, "code", None) or error_codes.AGENT_QUESTION_FAILED,
            )
            raise
        questions = question_card.normalize_questions(raw)
        await self._succeed_step("questions", {"count": len(questions)})
        return questions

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

        await self._begin_step(stage)
        if not self.enabled:
            # 开关关闭时 extra 恒为空，参数与既有单 Agent 路径逐字一致。
            try:
                result = await self._call_provider(factory, extra)
            except Exception as exc:
                await self._fail_step(
                    stage,
                    error_code=getattr(exc, "code", None)
                    or _STAGE_FAILURE_CODES.get(stage),
                )
                raise
            await self._succeed_step(stage, self._step_payload(stage, result))
            return result

        default_role = agent_roles.role_for_stage(stage)
        if default_role is None:
            raise AppError(error_codes.AGENT_ROLE_UNKNOWN, details={"stage": stage})

        # @mention 直接指派：只接管该角色声明支持的阶段，其余阶段沿用默认绑定。
        mentions = _parse_mentions_or_raise(query)
        role = next((item for item in mentions.roles if stage in item.stages), default_role)
        assignment = _assignment_payload(role, default_role)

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
                    payload={
                        "tool": tool_result.tool,
                        "reason": tool_result.reason,
                        **assignment,
                    },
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
            result = await self._call_provider(factory, params)
        except Exception as exc:
            error_code = getattr(exc, "code", None) or _STAGE_FAILURE_CODES.get(stage)
            await self._record(
                stage=stage,
                from_role=previous.key if previous else None,
                to_role=role.key,
                status=agent_handoffs.STATUS_FAILED,
                payload={"reason": type(exc).__name__, **assignment},
                error_code=error_code,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            await self._fail_step(stage, error_code=error_code)
            raise
        await self._record(
            stage=stage,
            from_role=previous.key if previous else None,
            to_role=role.key,
            status=agent_handoffs.STATUS_COMPLETED,
            payload={**summarize_payload(stage, result), **assignment},
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        await self._succeed_step(
            stage, {**self._step_payload(stage, result), **assignment}
        )
        return result

    async def _call_provider(self, factory: Callable[[dict], Any], params: Dict[str, Any]) -> Any:
        """在有工具循环时把 runner 绑定到当前上下文，provider 内部据此发起工具调用。"""
        if self.tool_loop is None:
            return await factory(params)
        token = agent_tool_calling.bind_runner(self.tool_loop)
        try:
            return await factory(params)
        finally:
            agent_tool_calling.reset_runner(token)

    def _step_payload(self, stage: str, result: Any) -> Dict[str, Any]:
        """checkpoint 步骤摘要：工具循环只记录轮数/工具名/错误码，不记录结果正文。"""
        payload = summarize_payload(stage, result)
        summary = self.tool_loop.summary() if self.tool_loop is not None else None
        if summary:
            payload["tool_calls"] = summary
        return payload

    async def _record(self, **fields: Any) -> None:
        if self.handoffs is None:
            return
        try:
            await self.handoffs.record(**fields)
        except Exception:  # noqa: BLE001 - 记录失败不影响业务结果
            logger.warning("写入多 Agent 交接记录失败：%s", fields.get("stage"), exc_info=True)

    async def _begin_step(self, stage: str) -> None:
        if self.checkpoints is None:
            return
        try:
            await self.checkpoints.begin(stage)
        except Exception:  # noqa: BLE001 - checkpoint 失败不影响生成
            logger.warning("开始 checkpoint 步骤失败：%s", stage, exc_info=True)

    async def _succeed_step(self, stage: str, payload: Optional[Dict[str, Any]] = None) -> None:
        if self.checkpoints is None:
            return
        try:
            await self.checkpoints.succeed(stage, payload)
        except Exception:  # noqa: BLE001
            logger.warning("完成 checkpoint 步骤失败：%s", stage, exc_info=True)

    async def _fail_step(self, stage: str, *, error_code: Optional[str] = None) -> None:
        if self.checkpoints is None:
            return
        try:
            await self.checkpoints.fail(stage, error_code=error_code)
        except Exception:  # noqa: BLE001
            logger.warning("失败 checkpoint 步骤记录失败：%s", stage, exc_info=True)

    async def attach_version(self, version_id: int) -> None:
        """artifact 步骤只引用版本号；路由在版本落库后回填。"""
        store = self.checkpoints
        attach = getattr(store, "attach_version", None)
        if attach is None:
            return
        try:
            await attach(version_id)
        except Exception:  # noqa: BLE001
            logger.warning("回填 artifact 版本引用失败：version=%s", version_id, exc_info=True)

    async def mark_failed(self, stage: str, error_code: Optional[str] = None) -> None:
        """路由在编排器之外判定失败（如产物结构校验）时补写步骤状态。"""
        await self._fail_step(stage, error_code=error_code)

    async def review(self, html: str, *, source: str = "") -> Optional[Dict[str, Any]]:
        """Reviewer 质检：本地结构校验 + 安全扫描，并写一条 ``review`` 交接记录。

        开关关闭时直接返回 None：不扫描、不写表，与单 Agent 行为等价；质检本身
        只做审计，不阻断产物保存与预览，异常一律降级为「跳过审计记录」。
        """
        if not self.enabled and self.checkpoints is None:
            return None
        started = time.monotonic()
        await self._begin_step(reviewer_gate.REVIEW_STAGE)
        try:
            report = reviewer_gate.review_artifact(html, source=source)
        except Exception:  # noqa: BLE001 - 质检属观测能力，不得影响生成结果
            logger.warning("Reviewer 质检执行失败，已跳过审计记录", exc_info=True)
            await self._fail_step(reviewer_gate.REVIEW_STAGE)
            return None
        await self._record(
            stage=reviewer_gate.REVIEW_STAGE,
            from_role=reviewer_gate.UPSTREAM_ROLE,
            to_role=reviewer_gate.REVIEWER_ROLE,
            status=(
                agent_handoffs.STATUS_COMPLETED
                if report["passed"]
                else agent_handoffs.STATUS_FAILED
            ),
            payload=reviewer_gate.summary_payload(report),
            error_code=report["error_code"],
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        if report["passed"]:
            await self._succeed_step(
                reviewer_gate.REVIEW_STAGE, reviewer_gate.summary_payload(report)
            )
        else:
            await self._fail_step(
                reviewer_gate.REVIEW_STAGE, error_code=report["error_code"]
            )
        return report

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
