"""Atoms Cloud 业务接口：全部要求登录，所有查询按 user_id 隔离。"""
import asyncio
import functools
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core import error_codes
from core.database import get_db
from core.exceptions import (
    AppError,
    ConflictError,
    InternalError,
    NotFoundError,
    ProviderError,
    SandboxUnavailableError,
    ValidationError,
)
from core.log_redaction import redact_sensitive_text
from dependencies.auth import get_current_user, get_stream_user
from dependencies.tools import scope_user_tool_settings
from models.acceptance_decision import AcceptanceDecision
from models.acceptance_repair import AcceptanceRepair
from models.acceptance_report import AcceptanceReport
from models.execution import Execution
from models.project_context import ProjectContext, ProjectKnowledge
from models.projects import Projects
from models.studio_contract_revision import StudioContractRevision
from models.studio_iterations import CHANGE_KINDS, GENERATION_MODES, StudioIteration, dumps_json, loads_json
from models.studio_messages import Studio_messages
from models.studio_versions import Studio_versions
from schemas.acceptance import (
    AcceptanceDecisionOut,
    AcceptanceDecisionRequest,
    AcceptanceRepairOut,
    AcceptanceReportListOut,
    AcceptanceReportOut,
    UnverifiedConfirmRequest,
)
from schemas.auth import UserResponse
from schemas.studio import (
    AgentHandoffOut,
    AgentHandoffsResponse,
    AgentQuestion,
    ArtifactRequest,
    BuildEventOut,
    BuildEventsResponse,
    BuildResponse,
    BuildStartResponse,
    ChangeRequest,
    CheckpointOut,
    CheckpointResumeResponse,
    CheckpointStepOut,
    ContractRevisionListOut,
    ContractRevisionOut,
    DiscardEditOut,
    DiscardEditRequest,
    DraftCommitOut,
    DraftListResponse,
    EditArtifactRequest,
    ExecutionResponse,
    KnowledgeEntryCreate,
    KnowledgeEntryOut,
    KnowledgeListResponse,
    MessageCreate,
    MessageOut,
    ModelOption,
    ModelsResponse,
    OutlineRequest,
    OutlineResponse,
    PlanPayload,
    PlanRequest,
    PlanResponse,
    ProjectContextOut,
    ProjectContextUpdate,
    ProjectCreate,
    ProjectDetail,
    ProjectSummary,
    QuestionAnswerRequest,
    QuestionAnswerResponse,
    QuestionAskRequest,
    QuestionAskResponse,
    RestoreRequest,
    TaskEnqueueRequest,
    TaskQueueListResponse,
    TaskQueueOut,
    TaskReorderRequest,
    ToolDescriptorOut,
    ToolRunRequest,
    ToolRunResponse,
    ToolsResponse,
    VersionBackfillResponse,
    VersionDetail,
    VersionListResponse,
    VersionSummary,
    WorkspaceReconcileOut,
)
from services import (
    acceptance,
    acceptance_repair,
    acceptance_runner,
    agent_handoffs,
    agent_orchestrator,
    agent_tool_calling,
    ai_call_archive,
    ai_usage,
    ai_usage_store,
    artifact_contract,
    artifact_patching,
    builtin_tools,  # noqa: F401 - 导入即注册内置工具
    contract_revision,
    feature_contract,
    generation_tools,
    model_narrative,
    project_context,
    question_card,
    reviewer_gate,
    security_scan,
    studio_checkpoints,
    task_queue,
    tool_executor,
    user_ai_config,
    version_detail,
    version_store,
    workspace_reconcile,
    workspace_selfcheck,
    write_tool_confirmations,
)
from services import build_events as build_log
from services import studio_output as studio_ai
from services.aihub import AllProvidersFailedError
from services.execution import ExecutionService
from services.studio_backfill import StudioBackfillService
from services.studio_iterations import (
    StudioIterationsService,
    classify_change_kind,
    version_fields,
)
from services.studio_validation import (
    validate_artifact_html,
    validate_outline_payload,
    validate_plan_payload,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/studio", tags=["studio"])

#: 构建事件流参数：轮询间隔、心跳间隔与单连接最长存活时间（秒）。
SSE_POLL_SECONDS = 0.4
SSE_HEARTBEAT_SECONDS = 15.0
SSE_MAX_SECONDS = 600.0

#: 三个阶段的中文提示，避免事件文案散落。
_STAGE_TEXT: Dict[str, Tuple[str, str]] = {
    "plan": ("开始生成计划", "计划已生成"),
    "outline": ("开始生成页面结构", "页面结构已生成"),
    "artifact": ("开始生成页面", "页面已生成"),
}



# ---------- Helpers ----------
def _snapshot_for(user_id: str, project_id: int):
    """构造项目仓库的 SnapshotService（只做读写，不负责建仓库）。"""
    from core.workspace import project_repo_dir, resolve_artifact_root
    from services.snapshot import SnapshotService

    repo = project_repo_dir(resolve_artifact_root(), user_id, project_id)
    return SnapshotService(repo)


def _commit_artifact_to_git(
    user_id: str, project_id: int, html: str
) -> Dict[str, Any]:
    """把产物作为**一次草稿提交**写入项目仓库，返回版本行的快照字段。

    2.0 版本模型：每次用户动作只产生一次草稿提交，不占版本号、不打 tag；
    版本 tag 只在用户显式“存为版本”时创建（见 services/version_store）。
    内容与当前提交一致时不产生空提交，``snapshot_reused`` 置 True。
    """
    from services.snapshot import content_sha256, tree_digest

    snapshot = _snapshot_for(user_id, project_id)
    snapshot.init_repo()
    commit_sha, reused = snapshot.commit(html)
    snapshot.move_current_ref(commit_sha)
    return {
        "commit_sha": commit_sha,
        "tag": None,
        "tree_digest": tree_digest(snapshot.read_tree(commit_sha)),
        "snapshot_bytes": len(html.encode("utf-8")),
        "entry_path": "src/index.html",
        "content_sha256": content_sha256(html),
        "snapshot_reused": reused,
    }


def _version_html(version: Optional[Studio_versions]) -> Optional[str]:
    """读版本入口文件：正文以 Git 仓库为权威，快照缺失/损坏返回 None。"""
    if version is None:
        return None
    return version_detail.read_version_artifact(version)


def _apply_manual_contract_patch(
    data: Any, base_version: Optional[Studio_versions]
) -> Tuple[Optional[Any], List[Dict[str, Any]]]:
    """手动编辑的契约来源：有 patch 走白名单变更，无 patch 原样继承父契约。

    patch 非法（白名单外字段、未知键、改后契约不合法）一律 422，不静默忽略。
    """
    parent = artifact_contract.contract_from_version(base_version)
    patch = getattr(data, "contract_patch", None)
    if patch is None:
        return parent, []
    try:
        return artifact_contract.apply_contract_patch(parent, patch)
    except artifact_contract.ContractPatchError as exc:
        code = (
            error_codes.STUDIO_CONTRACT_PATCH_FORBIDDEN
            if exc.reason == "forbidden_patch"
            else error_codes.STUDIO_CONTRACT_PATCH_INVALID
        )
        raise ValidationError(code, details={"reason": exc.reason, **exc.details}) from exc


def _manual_edit_security(html: str) -> Dict[str, Any]:
    """手动编辑安全扫描：默认 warn 只记录；block 模式只阻断三类硬阻断。"""
    report = security_scan.scan_manual_edit(html)
    if report.get("blocked"):
        raise ValidationError(
            error_codes.STUDIO_MANUAL_EDIT_BLOCKED,
            details={
                "mode": report.get("mode"),
                "hard_block_hits": report.get("hard_block_hits") or [],
                "findings": (report.get("warnings") or [])[:8],
            },
        )
    return report


async def _record_contract_revision(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    version_id: Optional[int],
    iteration_id: Optional[int],
    source: str,
    actor: str,
    parent: Optional[Any],
    current: Optional[Any],
    changes: Optional[List[Dict[str, Any]]] = None,
) -> None:
    """记录一次契约变更；没有差异（或未提供契约）时不写空记录。"""
    payload = (
        list(changes)
        if changes is not None
        else contract_revision.diff_contracts(parent, current)
    )
    await contract_revision.record_revision(
        db,
        user_id=user_id,
        project_id=project_id,
        version_id=version_id,
        iteration_id=iteration_id,
        source=source,
        actor=actor,
        changes=payload,
    )


def _on_mainline(snapshot: Any, version: Any, current_sha: Optional[str] = None) -> bool:
    """版本提交是否为当前指针的祖先（即是否在当前主线上）；旁支返回 False。"""
    ancestor = getattr(version, "commit_sha", None)
    descendant = current_sha if current_sha is not None else snapshot.current_ref_sha()
    return snapshot.is_ancestor(ancestor, descendant)


async def _next_confirmed_no(db: AsyncSession, user_id: str, project_id: int) -> int:
    """下一个版本号：按“存为版本”的确认顺序递增，与草稿行号无关。"""
    latest = await db.scalar(
        select(func.max(Studio_versions.confirmed_no)).where(
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == user_id,
        )
    )
    return int(latest or 0) + 1


def _write_version_html(version: Studio_versions, html: str) -> None:
    """把新正文写成**一次新草稿提交**并移动当前指针，已有 tag 原样保留。

    版本 tag 一旦打出即不可改写：验收修复/失败重写的写回不重写 tag，只推进草稿，
    旧 tag 仍指向它当初的提交（见设计 §1.7 与 ADR-0052）。
    """
    from services.snapshot import content_sha256, tree_digest

    snapshot = _snapshot_for(version.user_id, version.project_id)
    snapshot.init_repo()
    commit_sha, reused = snapshot.commit(html)
    snapshot.move_current_ref(commit_sha)
    version.commit_sha = commit_sha
    version.tree_digest = tree_digest(snapshot.read_tree(commit_sha))
    version.snapshot_bytes = len(html.encode("utf-8"))
    version.entry_path = "src/index.html"
    version.content_sha256 = content_sha256(html)
    version.snapshot_reused = reused


def _public_version_ref(version: Optional[Studio_versions]) -> str:
    """用户可见的版本标识：只给 tag；没有 tag 的草稿统一显示为“草稿”。"""
    tag = getattr(version, "tag", None)
    return tag or "草稿"


def _config_id(profile: Optional[str]) -> Optional[int]:
    """前端把用户自选配置的 id 作为 profile 传入；非法值按未指定处理。"""
    if not profile:
        return None
    try:
        return int(profile)
    except (TypeError, ValueError):
        return None


def _plan_request_text(plan: dict) -> str:
    return "\n".join([plan.get("summary", ""), "", *[
        f"{i}. {step.get('title', '')} — {step.get('detail', '')}"
        for i, step in enumerate(plan.get("steps", []), 1)
    ]])


async def _commit(db: AsyncSession):
    try:
        await db.commit()
    except Exception as exc:
        await db.rollback()
        logger.exception("Studio持久化失败")
        raise InternalError(error_codes.STUDIO_DB_COMMIT_FAILED) from exc


def _provider_details(exc: AllProvidersFailedError) -> Dict[str, Any]:
    """把供应商失败摘要放入 details：保留 provider/model/reason，不含密钥。"""
    details: Dict[str, Any] = {
        "providers": [
            {"provider": failure.provider, "model": failure.model, "reason": failure.reason}
            for failure in exc.failures
        ]
    }
    if any(failure.provider == user_ai_config.USER_PROVIDER_NAME for failure in exc.failures):
        details["fallback_message"] = "自选接入失败，已尝试回退系统默认供应商。"
    return details


def _parse_meta(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _message_out(row: Studio_messages) -> MessageOut:
    return MessageOut(
        id=row.id,
        role=row.role,
        kind=row.kind,
        content=row.content,
        meta=_parse_meta(row.meta),
        created_at=row.created_at,
    )


def _plan_to_text(plan: PlanPayload) -> str:
    lines = [plan.summary, ""]
    for index, step in enumerate(plan.steps, start=1):
        detail = step.get("detail") or ""
        lines.append(f"{index}. {step.get('title', '')}" + (f" — {detail}" if detail else ""))
    if plan.files:
        lines.append("")
        lines.append("产出文件：" + "、".join(item.get("path", "") for item in plan.files))
    return "\n".join(lines).strip()


async def _load_project(db: AsyncSession, project_id: int, user_id: str) -> Projects:
    result = await db.execute(
        select(Projects).where(Projects.id == project_id, Projects.user_id == user_id)
    )
    project = result.scalar_one_or_none()
    if project is None:
        # 越权与不存在统一返回 404，避免泄露资源是否存在。
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return project


async def _load_version(db: AsyncSession, version_id: int, user_id: str) -> Studio_versions:
    row = (
        await db.execute(
            select(Studio_versions).where(
                Studio_versions.id == version_id,
                Studio_versions.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        # 越权与不存在统一返回 404，避免泄露版本是否存在。
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return row


async def _load_previous_version(
    db: AsyncSession, version: Studio_versions, user_id: str
) -> Optional[Studio_versions]:
    """按父版本或版本号取上一版；父版本越权/跨项目时退回同项目上一版。"""
    if version.parent_version_id is not None:
        parent = (
            await db.execute(
                select(Studio_versions).where(
                    Studio_versions.id == version.parent_version_id,
                    Studio_versions.user_id == user_id,
                    Studio_versions.project_id == version.project_id,
                )
            )
        ).scalar_one_or_none()
        if parent is not None and parent.internal_version_no < version.internal_version_no:
            return parent
    return (
        await db.execute(
            select(Studio_versions)
            .where(
                Studio_versions.user_id == user_id,
                Studio_versions.project_id == version.project_id,
                Studio_versions.internal_version_no < version.internal_version_no,
            )
            .order_by(Studio_versions.internal_version_no.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def _current_version_tag(db: AsyncSession, project: Projects) -> Optional[str]:
    """当前指针指向版本的 tag；指向未存为版本的草稿时为空。"""
    if not project.current_version:
        return None
    return await db.scalar(
        select(Studio_versions.tag).where(
            Studio_versions.project_id == project.id,
            Studio_versions.user_id == project.user_id,
            Studio_versions.internal_version_no == project.current_version,
        )
    )


async def _summary(db: AsyncSession, project: Projects) -> ProjectSummary:
    # 版本数只计已存为版本（有 tag）的记录；草稿单独走 /drafts，不混进版本口径（ADR-0054）。
    count = await db.scalar(
        select(func.count(Studio_versions.id)).where(
            Studio_versions.project_id == project.id,
            Studio_versions.user_id == project.user_id,
            Studio_versions.tag.is_not(None),
        )
    )
    return ProjectSummary(
        id=project.id,
        name=project.name,
        description=project.description,
        status=project.status,
        current_version=project.current_version,
        current_version_tag=await _current_version_tag(db, project),
        preview_ready=bool(project.preview_ready),
        version_count=int(count or 0),
        updated_at=project.updated_at,
    )


async def _append_message(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: str,
    role: str,
    kind: str,
    content: str,
    meta: Optional[Dict[str, Any]] = None,
) -> Studio_messages:
    row = Studio_messages(
        user_id=user_id,
        project_id=project_id,
        role=role,
        kind=kind,
        content=content,
        meta=json.dumps(meta or {}, ensure_ascii=False),
    )
    db.add(row)
    await db.flush()
    return row


# ---------- 构建终端事件 ----------
async def _build_ctx(
    db: AsyncSession, *, project_id: int, user_id: str, build_id: Optional[str]
) -> Optional[Dict[str, Any]]:
    """校验并返回构建上下文；未传 build_id 时返回 None（不记录事件）。

    build_id 属于该用户/项目才有效，否则统一 404，避免泄露构建是否存在。
    """
    if not build_id:
        return None
    if not await build_log.build_exists(
        db, user_id=user_id, project_id=project_id, build_id=build_id
    ):
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return {"db": db, "project_id": project_id, "user_id": user_id, "build_id": build_id}


async def _emit_event(
    ctx: Optional[Dict[str, Any]],
    type: str,
    *,
    stage: Optional[str] = None,
    message: Optional[str] = None,
    data: Optional[Dict[str, Any]] = None,
) -> None:
    """写一条事件并立即提交，保证正在轮询的 SSE 连接能及时看到。

    事件失败只记日志，绝不阻断主流程（终端是观测能力，不是业务前置条件）。
    """
    if ctx is None:
        return
    try:
        await build_log.append_event(
            ctx["db"],
            user_id=ctx["user_id"],
            project_id=ctx["project_id"],
            build_id=ctx["build_id"],
            type=type,
            stage=stage,
            message=message,
            data=data,
        )
        await ctx["db"].commit()
    except Exception:  # noqa: BLE001 - 观测失败不影响业务
        logger.warning("写入构建事件失败：%s", type, exc_info=True)
        rollback = getattr(ctx["db"], "rollback", None)
        if rollback is not None:
            try:
                await rollback()
            except Exception:  # noqa: BLE001
                pass


def _usage_ctx(
    db: AsyncSession,
    *,
    user_id: str,
    build_id: Optional[str],
    project_id: Optional[int] = None,
    iteration_id: Optional[int] = None,
) -> Dict[str, Any]:
    """用量与调用留档的落库上下文：即使没有 build_id 也要记录到该用户/项目名下。"""
    return {
        "db": db,
        "user_id": user_id,
        "build_id": build_id,
        "project_id": project_id,
        "iteration_id": iteration_id,
    }


def _providers_summary(exc: AllProvidersFailedError) -> str:
    """降级全失败时把参与过的供应商列进日志，便于判断是配置还是供应商侧问题。"""
    names = [failure.provider for failure in exc.failures if failure.provider]
    return "providers=" + ",".join(sorted(dict.fromkeys(names)))


def _log_stage_failure(
    stage: str,
    exc: BaseException,
    *,
    user_id: str,
    project_id: Optional[int],
    build_id: Optional[str] = None,
    attempt: int = 1,
    extra: str = "",
) -> None:
    """生成链路失败日志：带齐 user/project/build/stage/attempt。

    此前这些日志只有异常类型名，用户报障时无法定位到具体用户、项目与构建；
    request_id 由日志记录工厂自动附加（见 core.request_id），无需在调用点传。
    只记异常类型名与脱敏截断后的短消息，不写提示词全文或堆栈正文。
    """
    detail = redact_sensitive_text(str(exc)).replace("\n", " ")[:200]
    logger.error(
        "生成链路失败 project_id=%s build_id=%s user_id=%s stage=%s attempt=%s error=%s detail=%s %s",
        project_id,
        build_id or "-",
        user_id,
        stage,
        attempt,
        type(exc).__name__,
        detail or "-",
        extra,
    )


def _run_id(build_id: Optional[str]) -> str:
    """交接记录的 run 标识：优先沿用构建会话，未开构建终端时按请求生成。"""
    return build_id or f"adhoc-{uuid.uuid4().hex[:12]}"


def _agent_runner(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    run_id: str,
    provider: Any,
    iteration_id: Optional[int] = None,
    resume_aliases: Optional[set] = None,
) -> agent_orchestrator.AgentOrchestrator:
    """开关打开时附带交接记录器；关闭时 recorder=None，保证零写入。"""
    enabled = agent_orchestrator.is_multi_agent_enabled()
    recorder = (
        agent_handoffs.HandoffRecorder(
            db, user_id=user_id, project_id=project_id, run_id=run_id
        )
        if enabled
        else None
    )
    tool_context = (
        generation_tools.GenerationToolContext(
            db, user_id=user_id, project_id=project_id, run_id=run_id
        )
        if enabled and tool_executor.is_tool_framework_enabled()
        else None
    )
    # 上下文开关关闭时保持 None：不创建、不查询，provider 参数与旧版逐字一致。
    context_builder = (
        project_context.ProjectContextBuilder(
            db, user_id=user_id, project_id=project_id
        )
        if project_context.is_project_context_enabled()
        else None
    )
    checkpoint_store = (
        studio_checkpoints.DbCheckpointStore(
            db, user_id=user_id, project_id=project_id, iteration_id=iteration_id
        )
        if studio_checkpoints.is_checkpoint_enabled()
        else None
    )
    # Phase 6 function-calling：独立于多 Agent 开关，仅由工具框架开关控制。
    tool_loop = (
        agent_tool_calling.ToolLoopRunner(
            db,
            user_id=user_id,
            project_id=project_id,
            run_id=run_id,
            iteration_id=iteration_id,
            blocked_aliases=frozenset(resume_aliases or ()),
        )
        if tool_executor.is_tool_framework_enabled()
        else None
    )
    return agent_orchestrator.AgentOrchestrator(
        provider,
        enabled=enabled,
        handoffs=recorder,
        tool_context=tool_context,
        project_context=context_builder,
        checkpoints=checkpoint_store,
        tool_loop=tool_loop,
    )


async def _ensure_checkpoint_iteration(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    requirement: str,
    change_kind: str = "initial",
    parent_version_id: Optional[int] = None,
    summary: Optional[str] = None,
) -> Optional[StudioIteration]:
    """checkpoint 开启时尽早创建 Iteration，让失败步骤也归属到可恢复的变更单。"""
    if not studio_checkpoints.is_checkpoint_enabled():
        return None
    iteration = await StudioIterationsService(db).create_iteration(
        user_id=user_id,
        project_id=project_id,
        change_kind=change_kind,
        requirement=requirement,
        parent_version_id=parent_version_id,
        summary=summary,
    )
    await _commit(db)
    return iteration


async def _emit_review(
    ctx: Optional[Dict[str, Any]],
    orchestrator: Optional[agent_orchestrator.AgentOrchestrator],
    html: str,
    *,
    source: str,
) -> None:
    """Reviewer 质检：开关关闭或无编排器时不扫描、不写记录、不发事件。"""
    if orchestrator is None:
        return
    report = await orchestrator.review(html, source=source)
    if report is None:
        return
    await _emit_event(
        ctx,
        build_log.LOG,
        message=reviewer_gate.summary_text(report),
        data={"review": reviewer_gate.summary_payload(report)},
    )


def _context_inputs(
    *,
    project_name: str = "",
    plan_summary: str = "",
    outline: Optional[Dict[str, Any]] = None,
    parent_html: Optional[str] = None,
    tool_results: str = "",
    feature_contract_labels: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """把阶段输入收敛成 ChangeContext 可消费的单一结构。"""
    return {
        "project_name": project_name,
        "plan": {"summary": plan_summary, "steps": []} if plan_summary else None,
        "outline": outline,
        "parent_html": parent_html,
        # 父版本功能契约：在 L0 作为「必须保留」的硬约束，不参与裁剪。
        "feature_contract": list(feature_contract_labels or []) or None,
        # 恢复生成：已执行写工具的结果摘要进入 L3，避免模型重复调用。
        "tool_results_text": tool_results,
    }


def _parent_contract_labels(base_version: Optional[Studio_versions]) -> List[str]:
    """父版本功能清单：生成时作为「必须保留」的合同，而不是事后检查。"""
    if base_version is None:
        return []
    return feature_contract.feature_labels(
        feature_contract.snapshot_from_version(base_version)
    )


async def _resume_tool_context(
    db: AsyncSession, *, user_id: str, project_id: int, iteration_id: int
) -> Dict[str, Any]:
    """恢复生成的工具上下文：已执行写工具摘要 + 需要阻断的别名。"""
    try:
        return await write_tool_confirmations.resume_context(
            db, user_id, project_id=project_id, iteration_id=iteration_id
        )
    except Exception:  # noqa: BLE001 - 上下文不可用不得阻断恢复
        logger.warning("读取写工具恢复上下文失败，按空上下文继续", exc_info=True)
        return {"text": "", "blocked_aliases": frozenset()}


def _mark_generation(
    manifest: Optional[Dict[str, Any]],
    mode: str,
    reason: Optional[str],
    *,
    stage: str = "artifact",
    previous: Optional[Dict[str, Any]] = None,
    outline_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """按阶段写生成方式与回退原因，并保留前一阶段（outline）的记录。

    旧键 ``generation_mode`` / ``fallback_reason`` 继续写入，保证既有读取方兼容；
    新键 ``<stage>_generation_mode`` / ``<stage>_fallback_reason`` 让每个阶段的原因
    都可审计，不会因后一阶段整份覆盖而丢失。产物阶段还会补记请求携带的
    Outline 生成路径，便于在变更单不在同一行时仍能追溯。
    """
    result = dict(manifest or {})
    for key in ("outline_generation_mode", "outline_fallback_reason"):
        if key in (previous or {}) and key not in result:
            result[key] = previous[key]
    if outline_mode and "outline_generation_mode" not in result:
        result["outline_generation_mode"] = outline_mode
    result[f"{stage}_generation_mode"] = mode
    result[f"{stage}_fallback_reason"] = reason
    result["generation_mode"] = mode
    result["fallback_reason"] = reason
    return result


def _needs_confirmation(
    pending: Dict[str, Any], *, iteration_id: Optional[int] = None
) -> ConflictError:
    """需要用户确认才能发布时返回 409，details.pending 说明确认类型。"""
    details: Dict[str, Any] = {"pending": pending}
    if iteration_id is not None:
        details["iteration_id"] = iteration_id
    return ConflictError(error_codes.STUDIO_CHANGE_NEEDS_CONFIRMATION, details=details)


def _contract_error(exc: Exception) -> AppError:
    """把契约领域异常映射为统一错误响应，保留最小冲突/缺失详情。"""
    if isinstance(exc, artifact_contract.ContractConflictError):
        return ConflictError(
            error_codes.STUDIO_CONTRACT_CONFLICT,
            details={"conflicts": exc.conflicts},
        )
    if isinstance(exc, artifact_contract.ContractIncompleteError):
        return ConflictError(
            error_codes.STUDIO_CONTRACT_INCOMPLETE,
            details={"missing": exc.missing},
        )
    return ValidationError(
        error_codes.STUDIO_CONTRACT_INVALID,
        details={"reason": str(exc) or "contract_invalid"},
    )


def _attach_contract_audit(
    manifest: Optional[Dict[str, Any]],
    contract: Optional[Any],
    outcome: Optional[acceptance.GateOutcome] = None,
) -> Dict[str, Any]:
    """把契约与被取代断言写进 context_manifest，不新增数据库列。"""
    result = dict(manifest or {})
    parsed = artifact_contract.contract_from_payload(contract) if contract is not None else None
    if parsed is not None:
        audit = dict(result.get("contract") or artifact_contract.contract_manifest(parsed))
        if outcome is not None and outcome.superseded_assertions:
            audit["superseded_assertions"] = [
                item.get("id") for item in outcome.superseded_assertions if item.get("id")
            ]
        result["contract"] = audit
    return result


def _resolve_change_kind(data: Any, **kwargs: Any) -> str:
    """兼容旧 generation_mode 字段：只有值属于变更类型时才回退使用。"""
    raw = getattr(data, "change_kind", None)
    legacy = getattr(data, "generation_mode", None)
    kind = raw or (legacy if legacy in CHANGE_KINDS else None)
    if kind and kind not in CHANGE_KINDS:
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": f"不支持的变更类型: {kind}"},
        )
    return kind or classify_change_kind(**kwargs)


async def _check_feature_contract(
    orchestrator: Any,
    *,
    requirement: str,
    revision_note: Optional[str],
    outline: Optional[Dict[str, Any]],
    base_version: Optional[Studio_versions],
    contract: Optional[Any] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """生成版本功能快照并对比父契约；疑似静默移除时才调用小模型确认。

    快照清单同时收 Outline 与契约 features；契约是版本元数据，不参与正文生成。
    """
    if not isinstance(outline, dict):
        snapshot = feature_contract.snapshot_from_version(base_version) if base_version else None
        return snapshot, None
    current = feature_contract.build_snapshot(outline, contract)
    parent = feature_contract.snapshot_from_version(base_version) if base_version else None
    if parent is None:
        return current, None
    coverage = feature_contract.check_coverage(
        parent,
        current,
        requirement=requirement,
        revision_note=revision_note or "",
    )
    if coverage.get("unexplained_removals"):
        decision = await orchestrator.confirm_feature_removal(
            requirement,
            coverage["unexplained_removals"],
            [item.get("label") for item in current.get("features") or []],
        )
        feature_contract.apply_confirmation(coverage, decision)
    return current, coverage


async def _previous_iteration_manifest(
    db: AsyncSession, *, iteration_id: Optional[int], user_id: str, project_id: int
) -> Optional[Dict[str, Any]]:
    """读取已落库的变更单清单，用于保留 outline 阶段的生成方式与回退原因。"""
    if iteration_id is None:
        return None
    iteration = await StudioIterationsService(db).get_iteration(
        iteration_id, user_id=user_id, project_id=project_id
    )
    if iteration is None:
        return None
    manifest = iteration.context_manifest_dict()
    return manifest if isinstance(manifest, dict) else None


async def _persist_pending_iteration(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    change_kind: str,
    generation_mode: str,
    requirement: str,
    revision_note: Optional[str],
    plan_summary: str,
    outline: Optional[Dict[str, Any]],
    parent_version_id: Optional[int],
    feature_snapshot: Optional[Dict[str, Any]],
    feature_coverage: Optional[Dict[str, Any]],
    manifest: Dict[str, Any],
    pending: Dict[str, Any],
) -> int:
    """待用户确认时先落库变更单（含上下文清单与功能覆盖），但不写版本。"""
    merged_manifest = dict(manifest or {})
    merged_manifest["pending_confirmation"] = pending
    if feature_coverage is not None:
        merged_manifest["feature_contract"] = feature_coverage
    fields: Dict[str, Any] = {
        "change_kind": change_kind,
        "generation_mode": generation_mode,
        "requirement": requirement,
        "revision_note": revision_note,
        "plan": {"summary": plan_summary, "steps": []},
        "parent_version_id": parent_version_id,
        "context_manifest": merged_manifest,
    }
    if outline is not None:
        fields["outline"] = outline
    if feature_snapshot is not None:
        fields["feature_snapshot"] = {
            "snapshot": feature_snapshot,
            "coverage": feature_coverage,
        }
    iterations = StudioIterationsService(db)
    if iteration_id is not None:
        iteration = await iterations.update_iteration(
            iteration_id, user_id=user_id, project_id=project_id, **fields
        )
        if iteration is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    else:
        iteration = await iterations.create_iteration(
            user_id=user_id, project_id=project_id, **fields
        )
    await _commit(db)
    return iteration.id


async def _generate_artifact(
    orchestrator: Any,
    *,
    project_name: str,
    requirement: str,
    plan_summary: str,
    outline: Dict[str, Any],
    profile: Optional[str],
    base_version: Optional[Studio_versions],
    change_kind: str,
    requested_mode: Optional[str] = None,
    tool_results: str = "",
    revision_note: Optional[str] = None,
    contract: Optional[Any] = None,
) -> Dict[str, Any]:
    """revision 优先分节替换；失败自动带完整旧页重试，仍失败则要求用户确认。

    返回 ``{html, generation_mode, fallback_reason, context_manifest,
    pending_confirmation}``；``pending_confirmation`` 非空表示未生成产物，调用方
    必须写入变更单并返回 409，不能静默整页重做。
    """
    plan = {"summary": plan_summary, "steps": []}
    parent_html_raw = _version_html(base_version)
    contract_labels = _parent_contract_labels(base_version)
    effective_plan_summary = plan_summary or (
        (base_version.plan_summary or "") if base_version else ""
    )

    def context_inputs(parent_html: Optional[str] = parent_html_raw) -> Dict[str, Any]:
        return _context_inputs(
            project_name=project_name,
            plan_summary=effective_plan_summary,
            outline=outline,
            parent_html=parent_html,
            tool_results=tool_results,
            feature_contract_labels=contract_labels,
        )

    def pending(reason: str) -> Dict[str, Any]:
        return {
            "html": None,
            "generation_mode": "fallback",
            "fallback_reason": reason,
            "context_manifest": orchestrator.last_context_manifest,
            "pending_confirmation": {"type": "full_rebuild", "reason": reason},
        }

    contract_payload = (
        contract.to_payload()
        if hasattr(contract, "to_payload")
        else (contract if isinstance(contract, dict) else None)
    )

    async def full(reason: Optional[str]) -> Dict[str, Any]:
        html = await orchestrator.artifact(
            requirement, plan, outline,
            profile=profile,
            context=parent_html_raw,
            base_version_id=base_version.id if base_version else None,
            change_inputs=context_inputs(),
            artifact_contract=contract_payload,
        )
        return {
            "html": html,
            "generation_mode": "fallback" if reason else "full",
            "fallback_reason": reason,
            "context_manifest": orchestrator.last_context_manifest,
            "pending_confirmation": None,
        }

    current_contract = (
        contract
        if hasattr(contract, "app")
        else artifact_contract.contract_from_payload(contract)
    )
    if (
        requested_mode != "fallback"
        and current_contract is not None
        and base_version is not None
        and artifact_contract.core_state_changed(
            artifact_contract.contract_from_version(base_version),
            current_contract,
        )
    ):
        # 初始状态是运行时语义，不能靠区块补丁改；走整页生成但不是“回退”。
        return await full(None)
    if change_kind != "revision" or base_version is None or requested_mode == "full":
        return await full(None)
    if requested_mode == "fallback":
        # 整页重做必须由用户显式确认（前端在 409 后带 generation_mode=fallback 重发）。
        return await full("requested_fallback")
    if artifact_patching.requires_full_rebuild(requirement, revision_note):
        # 布局/动画类修改通常落在 <style>/<script>，不在任何可替换区块内；
        # 分节替换只能把父区块原样返回，必须由用户确认后整页重做。
        return pending("layout_patch_requires_rebuild")
    parent_outline = loads_json(base_version.outline_json)
    if not isinstance(parent_outline, dict):
        return pending("parent_outline_missing")
    parent_html = parent_html_raw or ""
    marker_adapter = None
    if not artifact_patching.has_valid_section_markers(parent_html):
        try:
            parent_html = artifact_patching.ensure_section_markers(parent_html)
            marker_adapter = "lazy_injection"
        except artifact_patching.SectionMarkerError:
            return pending("parent_missing_markers")

    operations = artifact_patching.diff_outline(parent_outline, outline)
    if not operations:
        # Outline 无实质变化：分节补丁不可能改出任何内容，
        # 不能把父页面原样存成新版本（假 v2），交由用户确认整页重做。
        return pending("section_patch_no_change:no_affected_sections")
    replacements = [operation for operation in operations if operation["op"] in {"add", "update"}]
    if not replacements:
        try:
            html = artifact_patching.apply_section_patch(parent_html, {}, operations)
        except (artifact_patching.SectionPatchError, artifact_patching.SectionMarkerError) as exc:
            logger.warning("确定性删除失败，需要用户确认整页重做：%s", exc)
            return pending(f"section_patch_failed:{exc}")
        manifest = {
            "stage": "artifact",
            "deterministic_removal": True,
            "affected_sections": [operation["key"] for operation in operations],
        }
        if marker_adapter:
            manifest["marker_adapter"] = marker_adapter
        return {
            "html": html,
            "generation_mode": "section_patch",
            "fallback_reason": None,
            "context_manifest": manifest,
            "pending_confirmation": None,
        }
    if len(replacements) > artifact_patching.MAX_PATCH_SECTIONS:
        return pending("too_many_affected_sections")

    parent_sections = {
        section.key: section
        for section in artifact_patching.parse_marked_sections(parent_html)
    }
    affected_html = "\n".join(
        parent_sections[operation["key"]].block
        for operation in replacements
        if operation["key"] in parent_sections
    )
    last_error: Optional[Exception] = None
    # 第一次只带受影响区块；失败后自动带完整旧页重试一次，但输出仍只允许目标区块。
    for attempt in (1, 2):
        try:
            raw = await orchestrator.section_patch(
                requirement,
                plan,
                outline,
                operations,
                affected_html,
                artifact_patching.extract_design_tokens(parent_html),
                profile=profile,
                change_inputs=context_inputs(parent_html),
                parent_html=parent_html if attempt == 2 else None,
            )
            fragments = artifact_patching.parse_section_fragments(raw)
            html = artifact_patching.apply_section_patch(parent_html, fragments, operations)
            if artifact_patching.is_unchanged_html(parent_html, html):
                # 模型原样返回父区块：结构合法但没有实际修改，必须按失败处理，
                # 否则会把父页面保存成与上一版逐字节相同的新版本。
                raise artifact_patching.SectionPatchError("patched_html_unchanged")
            manifest = orchestrator.last_context_manifest or {}
            manifest["section_patch_attempts"] = attempt
            if marker_adapter:
                manifest["marker_adapter"] = marker_adapter
            return {
                "html": html,
                "generation_mode": "section_patch",
                "fallback_reason": None,
                "context_manifest": manifest,
                "pending_confirmation": None,
            }
        except (artifact_patching.SectionPatchError, artifact_patching.SectionMarkerError) as exc:
            last_error = exc
            logger.warning("分节替换第 %d 次失败：%s", attempt, exc)
        except AppError:
            raise
    return pending(f"section_patch_failed:{last_error}")


async def _persist_usage(
    ctx: Optional[Dict[str, Any]], stage: str, entries: List[Dict[str, Any]]
) -> None:
    """把阶段内每次调用落库；观测失败只记日志，不影响构建主流程。"""
    if not ctx or not entries:
        return
    try:
        await ai_usage_store.save_calls(
            ctx["db"],
            user_id=ctx["user_id"],
            build_id=ctx.get("build_id"),
            stage=stage,
            entries=entries,
        )
        await ctx["db"].commit()
    except Exception:  # noqa: BLE001 - 用量统计失败不影响业务
        logger.warning("写入 AI 用量失败：%s", stage, exc_info=True)
        rollback = getattr(ctx["db"], "rollback", None)
        if rollback is not None:
            try:
                await rollback()
            except Exception:  # noqa: BLE001
                pass


async def _persist_ai_calls(
    ctx: Optional[Dict[str, Any]], entries: List[Dict[str, Any]]
) -> None:
    """把阶段内每次模型往返留档落库；失败只记日志，不影响构建主流程。"""
    if not ctx or not entries:
        return
    try:
        await ai_call_archive.save_calls(ctx["db"], entries)
        await ctx["db"].commit()
    except Exception:  # noqa: BLE001 - 留档是观测能力，不阻断业务
        logger.warning("写入 AI 调用留档失败：%s", ctx.get("build_id") or "-", exc_info=True)
        rollback = getattr(ctx["db"], "rollback", None)
        if rollback is not None:
            try:
                await rollback()
            except Exception:  # noqa: BLE001
                pass


class _BuildStage:
    """阶段记录器：进入时发 stage_started，退出时发 stage_finished 或 error。

    ctx 为 None（未传 build_id）时全部为空操作；usage_ctx 始终存在，
    因此即使没有终端会话也能记录本次调用用量。
    """

    def __init__(
        self,
        ctx: Optional[Dict[str, Any]],
        stage: str,
        start: str,
        finish: str,
        *,
        usage_ctx: Optional[Dict[str, Any]] = None,
        requirement: str = "",
    ):
        self.ctx = ctx
        self.usage_ctx = usage_ctx
        self.stage = stage
        self.start_message = start
        self.finish_message = finish
        # @mention 指派会让本阶段由非默认角色执行，终端按实际角色展示。
        self.requirement = requirement
        self._started_at = 0.0
        self._usage_token = None
        self._archive_token = None
        self._narrative_token = None

    async def __aenter__(self) -> "_BuildStage":
        self._started_at = time.monotonic()
        self._usage_token = ai_usage.begin_stage(self.stage)
        # 调用留档：按阶段采集每次模型往返的摘要；无 build_id 也记录到该用户名下。
        usage_ctx = self.usage_ctx or {}
        self._archive_token = ai_call_archive.begin_stage(
            self.stage,
            user_id=usage_ctx.get("user_id"),
            project_id=usage_ctx.get("project_id") or (self.ctx or {}).get("project_id"),
            build_id=usage_ctx.get("build_id"),
            iteration_id=usage_ctx.get("iteration_id"),
        )
        # 阶段内采集 provider 思考正文；未返回思考时采集为空，不影响既有输出。
        self._narrative_token = model_narrative.begin_stage(self.stage)
        # 仅在多 Agent 开关打开时附带角色信息；关闭时事件 data 与既有形态一致。
        role = agent_orchestrator.resolve_stage_role(self.stage, self.requirement)
        data = {"agent_role": role.key, "agent_label": role.label} if role else None
        await _emit_event(
            self.ctx,
            build_log.STAGE_STARTED,
            stage=self.stage,
            message=self.start_message,
            data=data,
        )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        if self._narrative_token is not None:
            # 结束采集并清理 ContextVar；说明本身已由路由在阶段内取用。
            model_narrative.finish_stage(self._narrative_token)
            self._narrative_token = None
        usage = ai_usage.finish_stage(self._usage_token) if self._usage_token is not None else None
        # 先结束采集再落库：即使本阶段抛错，已经发生的往返也要留档。
        archive_entries = ai_call_archive.finish_stage(self._archive_token)
        self._archive_token = None
        fallbacks = ai_usage.fallbacks()
        duration_ms = int((time.monotonic() - self._started_at) * 1000)
        if usage:
            await _persist_usage(self.usage_ctx, self.stage, usage.get("entries") or [])
        if archive_entries:
            await _persist_ai_calls(self.usage_ctx, archive_entries)
        if exc is None:
            await _emit_event(
                self.ctx,
                build_log.STAGE_FINISHED,
                stage=self.stage,
                message=self.finish_message,
                data={"duration_ms": duration_ms, "usage": usage, "fallbacks": fallbacks},
            )
            return False

        if isinstance(exc, AppError):
            code = exc.code
            details = exc.details or {}
        else:  # 未转换的异常：只暴露错误类型，不泄露堆栈
            code = error_codes.INTERNAL_ERROR
            details = {"reason": type(exc).__name__}
        if fallbacks:
            details = {**details, "fallbacks": fallbacks}
        await _emit_event(
            self.ctx,
            build_log.ERROR,
            stage=self.stage,
            message=error_codes.ERROR_MESSAGES.get(code, error_codes.ERROR_MESSAGES[error_codes.INTERNAL_ERROR]),
            data={"code": code, "stage": self.stage, "details": details},
        )
        return False


async def _emit_delivery(
    ctx: Optional[Dict[str, Any]],
    *,
    html: str,
    preview_url: Optional[str],
    preview_details: Dict[str, Any],
    version_tag: Optional[str],
) -> None:
    """构建交付事件：写入 index.html → 沙箱摘要 → 完成（版本标识只给 tag）。"""
    if ctx is None:
        return
    size = len(html.encode("utf-8"))
    await _emit_event(
        ctx,
        build_log.FILE_CREATED,
        message=f"已写入 index.html（{size} 字节）",
        data={"name": "index.html", "bytes": size},
    )
    log_data = {
        "preview_ready": bool(preview_url),
        "stdout": preview_details.get("stdout", ""),
        "stderr": preview_details.get("stderr", ""),
        "files": preview_details.get("files", []),
        "port": preview_details.get("port"),
        "preview_url": preview_url,
        "reason": preview_details.get("reason"),
    }
    await _emit_event(
        ctx,
        build_log.LOG,
        message="沙箱预览已启动" if preview_url else "沙箱预览未启动（产物已保存，可稍后重试）",
        data=log_data,
    )
    await _emit_event(
        ctx,
        build_log.DONE,
        message="构建完成",
        data={"tag": version_tag, "preview_url": preview_url},
    )


def _stream_session_factory(db: AsyncSession) -> async_sessionmaker[AsyncSession]:
    """从请求会话的 bind 派生独立会话，避免复用请求事务/身份映射。"""
    bind = getattr(db, "bind", None)
    if bind is None:  # pragma: no cover - 正常注入的 AsyncSession 一定有 bind
        bind = db.sync_session.bind  # type: ignore[attr-defined]
    return async_sessionmaker(bind, expire_on_commit=False)


async def _require_build(
    db: AsyncSession, *, project_id: int, user_id: str, build_id: str
) -> None:
    if not await build_log.build_exists(
        db, user_id=user_id, project_id=project_id, build_id=build_id
    ):
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)



# ---------- Phase 12：任务队列接入 ----------
class _QueueAdmission:
    """一次生成请求的队列判定结果。

    - queued_task 非 None：请求已被排队，调用方立即返回 202；
    - inline_task_id 非 None：请求占用执行槽并同步执行，收尾时更新任务状态；
    - 两者均为 None：开关关闭或由 worker 执行，不触碰队列。
    """

    __slots__ = ("queued_task", "inline_task_id")

    def __init__(
        self,
        *,
        queued_task: Optional[Any] = None,
        inline_task_id: Optional[int] = None,
    ):
        self.queued_task = queued_task
        self.inline_task_id = inline_task_id


def _require_queue_enabled() -> None:
    if not task_queue.is_task_queue_enabled():
        raise ConflictError(error_codes.TASK_QUEUE_DISABLED)


async def _queue_admission(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    kind: str,
    payload: Dict[str, Any],
) -> _QueueAdmission:
    """关闭开关时零查询直接返回；打开时先校验项目归属再判定排队。"""
    if not task_queue.is_task_queue_enabled() or task_queue.executing_task_id() is not None:
        return _QueueAdmission()
    # 越权/不存在在此统一 404，避免给他人项目写入队列记录。
    await _load_project(db, project_id, user_id)
    task, started = await task_queue.admit_or_enqueue(
        db, user_id=user_id, project_id=project_id, kind=kind, payload=payload
    )
    if started:
        return _QueueAdmission(inline_task_id=task.id)
    return _QueueAdmission(queued_task=task)


def _queued_response(task: Any) -> JSONResponse:
    body = {
        "queued": True,
        "task": TaskQueueOut(**task_queue.serialize_task(task)).model_dump(mode="json"),
    }
    return JSONResponse(status_code=202, content=body)


def _generation_task(kind: str, payload_builder, summary_builder):
    """生成接口的队列装饰器：排队返回 202，立即执行则记录任务状态。

    开关关闭时 ``_queue_admission`` 直接返回空结果，不创建任务、不写库，
    因此请求路径与旧版同步执行完全一致。
    """

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            db = kwargs["db"]
            user = kwargs["current_user"]
            project_id = kwargs["project_id"]
            admission = await _queue_admission(
                db,
                user_id=user.id,
                project_id=project_id,
                kind=kind,
                payload=payload_builder(kwargs),
            )
            if admission.queued_task is not None:
                return _queued_response(admission.queued_task)
            try:
                result = await fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 - 记录失败后原样抛出，保持错误契约
                if admission.inline_task_id is not None:
                    await task_queue.mark_inline_failed(db, admission.inline_task_id, exc)
                raise
            if admission.inline_task_id is not None:
                await task_queue.mark_inline_succeeded(
                    db, admission.inline_task_id, summary_builder(kwargs, result)
                )
            return result

        return wrapper

    return decorator


def _plan_task_payload(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    data = kwargs["data"]
    return {
        "requirement": data.requirement,
        "profile": data.profile,
        "base_version_id": data.base_version_id,
        "change_kind": data.change_kind,
        "generation_mode": data.generation_mode,
        "build_id": kwargs.get("build_id"),
        "final": bool(kwargs.get("final")),
    }


def _plan_task_summary(_kwargs: Dict[str, Any], result: Any) -> Dict[str, Any]:
    return {"message_id": result.message.id, "model": result.model}


def _outline_task_payload(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    data = kwargs["data"]
    return {
        "requirement": data.requirement,
        "plan_summary": data.plan_summary,
        "profile": data.profile,
        "iteration_id": data.iteration_id,
        "base_version_id": data.base_version_id,
        "change_kind": data.change_kind,
        "build_id": kwargs.get("build_id"),
        "allow_full_rebuild": data.allow_full_rebuild,
    }


def _outline_task_summary(_kwargs: Dict[str, Any], result: Any) -> Dict[str, Any]:
    return {"title": result.outline.title, "model": result.model}


def _artifact_task_payload(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    data = kwargs["data"]
    return {
        "requirement": data.requirement,
        "plan_summary": data.plan_summary,
        "outline": data.outline.model_dump(),
        "profile": data.profile,
        "base_version_id": data.base_version_id,
        "revision_note": data.revision_note,
        "iteration_id": data.iteration_id,
        "change_kind": data.change_kind,
        "generation_mode": data.generation_mode,
        "outline_mode": data.outline_mode,
        "confirm_feature_removal": data.confirm_feature_removal,
        "build_id": kwargs.get("build_id"),
    }


def _artifact_task_summary(_kwargs: Dict[str, Any], result: Any) -> Dict[str, Any]:
    return {
        "version_id": result.version.id,
        "tag": result.version.tag,
        "preview_url": result.preview_url,
    }


# ---------- Routes ----------
@router.get("/models", response_model=ModelsResponse)
async def list_models(
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ModelsResponse:
    """可切换的模型选项：数量与用户已添加的 API Key 一一对应。"""
    rows = await user_ai_config.list_configs(db, current_user.id)
    profiles = [
        ModelOption(
            key=str(row.id),
            model=row.model,
            label=row.name,
            hint=f"自选接入 · {row.model}",
            provider=user_ai_config.USER_PROVIDER_NAME,
            provider_label="自选接入",
            model_label=row.model,
        )
        for row in rows
    ]
    return ModelsResponse(
        profiles=profiles,
        default_profile=profiles[0].key if profiles else "",
        multi_agent_enabled=agent_orchestrator.is_multi_agent_enabled(),
    )


@router.get("/projects", response_model=List[ProjectSummary])
async def list_projects(
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[ProjectSummary]:
    result = await db.execute(
        select(Projects)
        .where(Projects.user_id == current_user.id)
        .order_by(Projects.updated_at.desc(), Projects.id.desc())
        .limit(60)
    )
    return [await _summary(db, project) for project in result.scalars().all()]


@router.post("/projects", response_model=ProjectSummary, status_code=201)
async def create_project(
    data: ProjectCreate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectSummary:
    project = Projects(
        user_id=current_user.id,
        name=data.name.strip(),
        description=data.description.strip(),
        status="active",
        current_version=0,
        preview_ready=False,
        workspace_state="ready",
    )
    db.add(project)
    await _commit(db)

    # 2.0：每项目一个 Git 仓库，建项目即初始化工作副本（草稿分支）。
    from core.workspace import project_repo_dir, resolve_artifact_root
    from services.snapshot import SnapshotService

    repo = project_repo_dir(resolve_artifact_root(), current_user.id, project.id)
    SnapshotService(repo).init_repo()
    return await _summary(db, project)


@router.get("/projects/{project_id}", response_model=ProjectDetail)
async def get_project(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectDetail:
    project = await _load_project(db, project_id, current_user.id)

    messages = (
        await db.execute(
            select(Studio_messages)
            .where(
                Studio_messages.project_id == project_id,
                Studio_messages.user_id == current_user.id,
            )
            .order_by(Studio_messages.id.asc())
            .limit(400)
        )
    ).scalars().all()

    versions = (
        await db.execute(
            select(Studio_versions)
            .where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
            )
            .order_by(Studio_versions.internal_version_no.desc())
        )
    ).scalars().all()

    # 主线判定：以当前指针为基准，版本提交是它的祖先即在主线上，否则是旁支。
    snapshot = _snapshot_for(current_user.id, project_id)
    current_sha = snapshot.current_ref_sha()

    current_artifact: Optional[str] = None
    if versions and project.current_version:
        for row in versions:
            if row.internal_version_no == project.current_version:
                current_artifact = version_detail.read_version_artifact(row)
                break

    return ProjectDetail(
        project=await _summary(db, project),
        messages=[_message_out(row) for row in messages],
        versions=[
            VersionSummary(
                id=row.id,
                internal_version_no=row.internal_version_no,
                label=row.label,
                created_at=row.created_at,
                acceptance_status=row.acceptance_status,
                tag=row.tag,
                change_kind=row.change_kind,
                on_mainline=_on_mainline(snapshot, row, current_sha),
            )
            for row in versions
        ],
        current_artifact=current_artifact,
    )


@router.get(
    "/projects/{project_id}/agents/handoffs",
    response_model=AgentHandoffsResponse,
)
async def list_agent_handoffs(
    project_id: int,
    run_id: Optional[str] = Query(default=None, max_length=64),
    limit: int = Query(default=50, ge=1, le=200),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AgentHandoffsResponse:
    """只读查询项目的角色交接记录；越权与不存在统一 404，不泄露存在性。"""
    await _load_project(db, project_id, current_user.id)
    rows = await agent_handoffs.list_handoffs(
        db,
        user_id=current_user.id,
        project_id=project_id,
        run_id=run_id,
        limit=limit,
    )
    return AgentHandoffsResponse(
        handoffs=[AgentHandoffOut(**agent_handoffs.serialize_handoff(row)) for row in rows]
    )


@router.get(
    "/tools",
    response_model=ToolsResponse,
    dependencies=[Depends(scope_user_tool_settings)],
)
async def list_tools(
    _current_user: UserResponse = Depends(get_current_user),
) -> ToolsResponse:
    """列出当前可用工具；开关关闭时返回空列表（能力未启用）。"""
    return ToolsResponse(
        tools=[
            ToolDescriptorOut(
                **spec.to_dict(),
                available=tool_executor.is_tool_available(spec),
            )
            for spec in tool_executor.list_available_tools()
        ]
    )


@router.post(
    "/projects/{project_id}/tools/{tool_name}/run",
    response_model=ToolRunResponse,
    dependencies=[Depends(scope_user_tool_settings)],
)
async def run_tool(
    project_id: int,
    tool_name: str,
    data: ToolRunRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ToolRunResponse:
    """在指定项目上执行内置工具；先校验项目归属，越权与不存在统一 404。"""
    await _load_project(db, project_id, current_user.id)
    context = tool_executor.ToolContext(
        db=db, user_id=current_user.id, project_id=project_id
    )
    result = await tool_executor.execute_tool(
        tool_name,
        context=context,
        permissions=tool_executor.permissions_for_user(current_user),
        raw_input=data.input,
        confirmed=data.confirm,
    )
    return ToolRunResponse(
        name=result.name, output=result.output, duration_ms=result.duration_ms
    )


async def _context_out(
    db: AsyncSession, *, project_id: int, user_id: str
) -> ProjectContextOut:
    """读取项目上下文快照；不存在时返回空说明与 0 条知识。"""
    row = (
        await db.execute(
            select(ProjectContext).where(
                ProjectContext.user_id == user_id,
                ProjectContext.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    count = await db.scalar(
        select(func.count(ProjectKnowledge.id)).where(
            ProjectKnowledge.user_id == user_id,
            ProjectKnowledge.project_id == project_id,
        )
    )
    return ProjectContextOut(
        project_id=project_id,
        system_prompt=row.system_prompt if row is not None else "",
        enabled=project_context.is_project_context_enabled(),
        knowledge_count=int(count or 0),
        prompt_char_limit=project_context.MAX_PROMPT_CHARS,
        updated_at=row.updated_at if row is not None else None,
    )


@router.get("/projects/{project_id}/context", response_model=ProjectContextOut)
async def get_project_context(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectContextOut:
    """读取工作区级长期说明；越权与不存在统一 404。"""
    await _load_project(db, project_id, current_user.id)
    return await _context_out(db, project_id=project_id, user_id=current_user.id)


@router.put("/projects/{project_id}/context", response_model=ProjectContextOut)
async def update_project_context(
    project_id: int,
    data: ProjectContextUpdate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectContextOut:
    """写入或覆盖工作区长期说明（每个项目一条，按 user_id + project_id 隔离）。"""
    await _load_project(db, project_id, current_user.id)
    row = (
        await db.execute(
            select(ProjectContext).where(
                ProjectContext.user_id == current_user.id,
                ProjectContext.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = ProjectContext(
            user_id=current_user.id, project_id=project_id, system_prompt=data.system_prompt
        )
        db.add(row)
    else:
        row.system_prompt = data.system_prompt
    await _commit(db)
    await db.refresh(row)
    return await _context_out(db, project_id=project_id, user_id=current_user.id)


@router.get("/projects/{project_id}/knowledge", response_model=KnowledgeListResponse)
async def list_knowledge(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeListResponse:
    """列出项目知识条目（最新在前，最多 200 条，与检索候选上限一致）。"""
    await _load_project(db, project_id, current_user.id)
    rows = (
        await db.execute(
            select(ProjectKnowledge)
            .where(
                ProjectKnowledge.user_id == current_user.id,
                ProjectKnowledge.project_id == project_id,
            )
            .order_by(ProjectKnowledge.id.desc())
            .limit(project_context.KNOWLEDGE_QUERY_LIMIT)
        )
    ).scalars().all()
    total = await db.scalar(
        select(func.count(ProjectKnowledge.id)).where(
            ProjectKnowledge.user_id == current_user.id,
            ProjectKnowledge.project_id == project_id,
        )
    )
    return KnowledgeListResponse(
        entries=[
            KnowledgeEntryOut(
                id=row.id, title=row.title or "", content=row.content, created_at=row.created_at
            )
            for row in rows
        ],
        count=int(total or 0),
    )


@router.post(
    "/projects/{project_id}/knowledge", response_model=KnowledgeEntryOut, status_code=201
)
async def create_knowledge(
    project_id: int,
    data: KnowledgeEntryCreate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> KnowledgeEntryOut:
    """新增一条知识文本；不做向量化，生成时按 BM25 检索注入。"""
    await _load_project(db, project_id, current_user.id)
    row = ProjectKnowledge(
        user_id=current_user.id,
        project_id=project_id,
        title=data.title,
        content=data.content,
    )
    db.add(row)
    await _commit(db)
    await db.refresh(row)
    return KnowledgeEntryOut(
        id=row.id, title=row.title or "", content=row.content, created_at=row.created_at
    )


@router.delete("/projects/{project_id}/knowledge/{entry_id}")
async def delete_knowledge(
    project_id: int,
    entry_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    """删除知识条目；不属于当前用户/项目时按不存在处理。"""
    await _load_project(db, project_id, current_user.id)
    row = (
        await db.execute(
            select(ProjectKnowledge).where(
                ProjectKnowledge.id == entry_id,
                ProjectKnowledge.user_id == current_user.id,
                ProjectKnowledge.project_id == project_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise NotFoundError(error_codes.STUDIO_KNOWLEDGE_NOT_FOUND)
    await db.delete(row)
    await _commit(db)
    return {"deleted": True, "id": entry_id}


# ---------- Phase 12：任务队列接口 ----------
_TASK_PAYLOAD_MODELS = {
    "plan": PlanRequest,
    "outline": OutlineRequest,
    "artifact": ArtifactRequest,
}


def _task_out(row: Any) -> TaskQueueOut:
    return TaskQueueOut(**task_queue.serialize_task(row))


def _validated_task_payload(kind: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """用手动入队参数做一次与生成接口同源的校验，避免坏参数进队列。"""
    model = _TASK_PAYLOAD_MODELS.get(kind)
    if model is None:
        raise ValidationError(error_codes.INTERNAL_VALIDATION_FAILED, details={"reason": "kind"})
    try:
        return model(**payload).model_dump()
    except Exception as exc:  # noqa: BLE001 - Pydantic 校验失败统一转业务 422
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": type(exc).__name__},
        ) from exc


@router.get("/projects/{project_id}/tasks", response_model=TaskQueueListResponse)
async def list_project_tasks(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueListResponse:
    """按项目列出任务；只返回当前用户自己的记录。"""
    await _load_project(db, project_id, current_user.id)
    rows = await task_queue.list_tasks(
        db, user_id=current_user.id, project_id=project_id
    )
    return TaskQueueListResponse(
        enabled=task_queue.is_task_queue_enabled(),
        tasks=[_task_out(row) for row in rows],
    )


@router.post(
    "/projects/{project_id}/tasks", response_model=TaskQueueOut, status_code=201
)
async def enqueue_project_task(
    project_id: int,
    data: TaskEnqueueRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueOut:
    """手动入队后续指令；执行由进程内 worker 按顺序调度。"""
    await _load_project(db, project_id, current_user.id)
    _require_queue_enabled()
    payload = _validated_task_payload(data.kind, data.payload)
    row = await task_queue.enqueue(
        db,
        user_id=current_user.id,
        project_id=project_id,
        kind=data.kind,
        payload=payload,
    )
    return _task_out(row)


@router.get(
    "/projects/{project_id}/tasks/{task_id}", response_model=TaskQueueOut
)
async def get_project_task(
    project_id: int,
    task_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueOut:
    await _load_project(db, project_id, current_user.id)
    row = await task_queue.get_task(
        db, user_id=current_user.id, project_id=project_id, task_id=task_id
    )
    return _task_out(row)


@router.post(
    "/projects/{project_id}/tasks/{task_id}/reorder", response_model=TaskQueueOut
)
async def reorder_project_task(
    project_id: int,
    task_id: int,
    data: TaskReorderRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueOut:
    await _load_project(db, project_id, current_user.id)
    _require_queue_enabled()
    row = await task_queue.get_task(
        db, user_id=current_user.id, project_id=project_id, task_id=task_id
    )
    row = await task_queue.reorder(db, row, data.position)
    return _task_out(row)


@router.post(
    "/projects/{project_id}/tasks/{task_id}/pause", response_model=TaskQueueOut
)
async def pause_project_task(
    project_id: int,
    task_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueOut:
    await _load_project(db, project_id, current_user.id)
    _require_queue_enabled()
    row = await task_queue.get_task(
        db, user_id=current_user.id, project_id=project_id, task_id=task_id
    )
    row = await task_queue.pause(db, row)
    return _task_out(row)


@router.post(
    "/projects/{project_id}/tasks/{task_id}/resume", response_model=TaskQueueOut
)
async def resume_project_task(
    project_id: int,
    task_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueOut:
    await _load_project(db, project_id, current_user.id)
    _require_queue_enabled()
    row = await task_queue.get_task(
        db, user_id=current_user.id, project_id=project_id, task_id=task_id
    )
    row = await task_queue.resume(db, row)
    return _task_out(row)


@router.post(
    "/projects/{project_id}/tasks/{task_id}/cancel", response_model=TaskQueueOut
)
async def cancel_project_task(
    project_id: int,
    task_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TaskQueueOut:
    await _load_project(db, project_id, current_user.id)
    _require_queue_enabled()
    row = await task_queue.get_task(
        db, user_id=current_user.id, project_id=project_id, task_id=task_id
    )
    row = await task_queue.cancel(db, row)
    return _task_out(row)


@router.delete("/projects/{project_id}")
async def delete_project(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Dict[str, Any]:
    project = await _load_project(db, project_id, current_user.id)
    await db.execute(delete(Studio_messages).where(
        Studio_messages.project_id == project.id,
        Studio_messages.user_id == current_user.id,
    ))
    await db.execute(delete(Studio_versions).where(
        Studio_versions.project_id == project.id,
        Studio_versions.user_id == current_user.id,
    ))
    await db.execute(delete(ProjectContext).where(
        ProjectContext.project_id == project.id,
        ProjectContext.user_id == current_user.id,
    ))
    await db.execute(delete(ProjectKnowledge).where(
        ProjectKnowledge.project_id == project.id,
        ProjectKnowledge.user_id == current_user.id,
    ))
    await task_queue.delete_project_tasks(
        db, user_id=current_user.id, project_id=project.id
    )
    await db.delete(project)
    await _commit(db)
    return {"deleted": True, "id": project_id}


@router.post("/projects/{project_id}/messages", response_model=MessageOut, status_code=201)
async def append_message(
    project_id: int,
    data: MessageCreate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> MessageOut:
    await _load_project(db, project_id, current_user.id)
    row = await _append_message(
        db,
        project_id=project_id,
        user_id=current_user.id,
        role=data.role,
        kind=data.kind,
        content=data.content,
        meta=data.meta,
    )
    await _commit(db)
    return _message_out(row)


@router.post(
    "/projects/{project_id}/questions",
    response_model=QuestionAskResponse,
)
async def ask_questions(
    project_id: int,
    data: QuestionAskRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> QuestionAskResponse:
    """问题卡：多 Agent 开关打开时由计划角色先追问；关闭时零调用直接返回空。"""
    await _load_project(db, project_id, current_user.id)
    model = studio_ai.resolve_model(data.profile)
    if not agent_orchestrator.is_multi_agent_enabled():
        return QuestionAskResponse(questions=[], message=None, model=model)

    checkpoint_iteration = await _ensure_checkpoint_iteration(
        db,
        user_id=current_user.id,
        project_id=project_id,
        requirement=data.requirement,
    )
    iteration_id = checkpoint_iteration.id if checkpoint_iteration else None

    async with user_ai_config.activate_user_provider(
        db, current_user.id, _config_id(data.profile)
    ) as provider:
        orchestrator = _agent_runner(
            db,
            user_id=current_user.id,
            project_id=project_id,
            run_id=_run_id(None),
            provider=studio_ai.get_provider(),
            iteration_id=iteration_id,
        )
        try:
            questions = await orchestrator.questions(
                data.requirement, profile=data.profile
            )
        except AppError:
            raise
        except AllProvidersFailedError as exc:
            _log_stage_failure(
                "questions",
                exc,
                user_id=current_user.id,
                project_id=project_id,
                extra=_providers_summary(exc),
            )
            raise ProviderError(
                error_codes.AGENT_QUESTION_FAILED, details=_provider_details(exc)
            ) from exc
        except Exception as exc:  # noqa: BLE001 - 结构非法与供应商异常统一归一化
            _log_stage_failure(
                "questions", exc, user_id=current_user.id, project_id=project_id
            )
            raise ProviderError(error_codes.AGENT_QUESTION_FAILED) from exc
        model = provider.model if provider is not None else model

    if not questions:
        return QuestionAskResponse(
            questions=[], message=None, model=model, iteration_id=iteration_id
        )

    message = await _append_message(
        db,
        project_id=project_id,
        user_id=current_user.id,
        role="assistant",
        kind="question",
        content=question_card.question_text(questions),
        meta={
            "questions": questions,
            "requirement": data.requirement,
            "answered": False,
            "model": model,
        },
    )
    await _commit(db)
    return QuestionAskResponse(
        questions=[AgentQuestion(**item) for item in questions],
        message=_message_out(message),
        model=model,
        iteration_id=iteration_id,
    )


@router.post(
    "/projects/{project_id}/questions/{message_id}/answer",
    response_model=QuestionAnswerResponse,
)
async def answer_question(
    project_id: int,
    message_id: int,
    data: QuestionAnswerRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> QuestionAnswerResponse:
    """回答问题卡：校验归属与答案完整性，把问答拼回需求供计划链路继续。"""
    await _load_project(db, project_id, current_user.id)
    row = await db.get(Studio_messages, message_id)
    if (
        row is None
        or row.user_id != current_user.id
        or row.project_id != project_id
        or row.kind != "question"
    ):
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    meta = _parse_meta(row.meta)
    if meta.get("answered") is True:
        raise ConflictError(error_codes.INTERNAL_STATE_CONFLICT)
    try:
        questions = question_card.normalize_questions(meta.get("questions"))
        if not questions:
            raise question_card.QuestionPayloadError("问题卡缺少问题")
        answers = question_card.normalize_answers(
            questions, [item.model_dump() for item in data.answers]
        )
    except question_card.QuestionPayloadError as exc:
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED, details={"reason": str(exc)}
        ) from exc

    requirement = question_card.compose_requirement(
        str(meta.get("requirement") or ""), questions, answers
    )
    answer_pairs = question_card.serialize_answers(questions, answers)
    message = await _append_message(
        db,
        project_id=project_id,
        user_id=current_user.id,
        role="user",
        kind="answer",
        content=requirement,
        meta={"question_message_id": row.id, "answers": answer_pairs},
    )
    meta.update(answered=True, answers=answer_pairs)
    row.meta = json.dumps(meta, ensure_ascii=False)
    await _commit(db)
    return QuestionAnswerResponse(
        requirement=requirement, message=_message_out(message)
    )


@router.post("/projects/{project_id}/plan", response_model=PlanResponse)
@_generation_task("plan", _plan_task_payload, _plan_task_summary)
async def plan(
    project_id: int,
    data: PlanRequest,
    build_id: Optional[str] = Query(default=None, max_length=64),
    final: bool = Query(default=False),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> PlanResponse:
    """阶段一：把需求拆成结构化计划，等用户确认后再执行。

    final=true 表示该构建会话只产出计划（前端确认后会另开会话），
    阶段结束后立即追加 done 事件并关闭 SSE，避免流挂到超时上限。
    """
    project = await _load_project(db, project_id, current_user.id)
    project_name = project.name
    base_version = None
    if data.base_version_id is not None:
        base_version = (
            await db.execute(
                select(Studio_versions).where(
                    Studio_versions.id == data.base_version_id,
                    Studio_versions.project_id == project_id,
                    Studio_versions.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if base_version is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    ctx = await _build_ctx(
        db, project_id=project_id, user_id=current_user.id, build_id=build_id
    )
    await _commit(db)
    run_id = _run_id(build_id)

    # checkpoint 开启时尽早创建 Iteration；重放已有计划时复用原变更单，避免重复创建。
    checkpoint_iteration: Optional[StudioIteration] = None
    if studio_checkpoints.is_checkpoint_enabled():
        latest_plan = (
            await db.execute(
                select(Studio_messages)
                .where(
                    Studio_messages.project_id == project_id,
                    Studio_messages.user_id == current_user.id,
                    Studio_messages.kind == "plan",
                )
                .order_by(Studio_messages.id.desc())
            )
        ).scalars().first()
        latest_user = (
            await db.execute(
                select(Studio_messages)
                .where(
                    Studio_messages.project_id == project_id,
                    Studio_messages.user_id == current_user.id,
                    Studio_messages.role == "user",
                )
                .order_by(Studio_messages.id.desc())
            )
        ).scalars().first()
        latest_meta = _parse_meta(latest_plan.meta) if latest_plan is not None else {}
        replay_match = (
            latest_plan is not None
            and latest_meta.get("requirement_message_id")
            == (latest_user.id if latest_user else None)
            and latest_meta.get("requirement") == data.requirement
        )
        if not replay_match:
            checkpoint_iteration = await _ensure_checkpoint_iteration(
                db,
                user_id=current_user.id,
                project_id=project_id,
                requirement=data.requirement,
                change_kind=_resolve_change_kind(
                    data, base_version_id=data.base_version_id
                ),
                parent_version_id=base_version.id if base_version else None,
            )

    async with _BuildStage(
        ctx, "plan", *_STAGE_TEXT["plan"],
        usage_ctx=_usage_ctx(
            db,
            user_id=current_user.id,
            build_id=build_id,
            project_id=project_id,
            iteration_id=checkpoint_iteration.id if checkpoint_iteration else None,
        ),
        requirement=data.requirement,
    ):
        async with user_ai_config.activate_user_provider(
            db, current_user.id, _config_id(data.profile)
        ) as provider:
            orchestrator = _agent_runner(
                db,
                user_id=current_user.id,
                project_id=project_id,
                run_id=run_id,
                provider=studio_ai.get_provider(),
                iteration_id=checkpoint_iteration.id if checkpoint_iteration else None,
            )
            try:
                raw_plan = await orchestrator.plan(
                    data.requirement,
                    project_name=project_name,
                    profile=data.profile,
                    change_inputs=_context_inputs(
                        project_name=project_name,
                        parent_html=_version_html(base_version),
                    ),
                )
            except AppError:
                raise
            except AllProvidersFailedError as exc:
                _log_stage_failure(
                    "plan",
                    exc,
                    user_id=current_user.id,
                    project_id=project_id,
                    build_id=build_id,
                    extra=_providers_summary(exc),
                )
                raise ProviderError(
                    error_codes.STUDIO_PLAN_FAILED, details=_provider_details(exc)
                ) from exc
            except Exception as exc:  # noqa: BLE001
                _log_stage_failure(
                    "plan",
                    exc,
                    user_id=current_user.id,
                    project_id=project_id,
                    build_id=build_id,
                )
                raise ProviderError(error_codes.STUDIO_PLAN_FAILED) from exc
            context_manifest = orchestrator.last_context_manifest

        try:
            payload = validate_plan_payload(raw_plan)
        except ValueError as exc:
            raise ProviderError(
                error_codes.STUDIO_PLAN_INVALID, details={"reason": str(exc)}
            ) from exc
        text = _plan_to_text(payload)
        model = provider.model if provider is not None else studio_ai.resolve_model(data.profile)
        change_kind = _resolve_change_kind(
            data, base_version_id=data.base_version_id
        )
        parent_contract = artifact_contract.contract_from_version(base_version)
        try:
            plan_contract = artifact_contract.build_contract(
                data.requirement,
                revision_note=data.requirement if change_kind == "revision" else "",
                base_version_id=base_version.id if base_version else None,
                parent=parent_contract,
                plan=payload,
            )
            payload = payload.model_copy(update={"contract": plan_contract.to_payload()})
            context_manifest = _attach_contract_audit(context_manifest, plan_contract)
        except (
            artifact_contract.ContractValidationError,
            artifact_contract.ContractConflictError,
            artifact_contract.ContractIncompleteError,
        ) as exc:
            raise _contract_error(exc) from exc

        project = await _load_project(db, project_id, current_user.id)
        existing = (await db.execute(select(Studio_messages).where(
            Studio_messages.project_id == project_id,
            Studio_messages.user_id == current_user.id,
            Studio_messages.kind == "plan",
        ).order_by(Studio_messages.id.desc()))).scalars().first()
        latest_user = (await db.execute(select(Studio_messages).where(
            Studio_messages.project_id == project_id,
            Studio_messages.user_id == current_user.id,
            Studio_messages.role == "user",
        ).order_by(Studio_messages.id.desc()))).scalars().first()
        if existing and _parse_meta(existing.meta).get("requirement_message_id") == (latest_user.id if latest_user else None) and _parse_meta(existing.meta).get("requirement") == data.requirement:
            response = PlanResponse(
                plan=PlanPayload(**_parse_meta(existing.meta)["plan"]),
                message=_message_out(existing),
                model=model,
                iteration_id=_parse_meta(existing.meta).get("iteration_id"),
            )
        else:
            iteration_service = StudioIterationsService(db)
            if checkpoint_iteration is not None:
                iteration = await iteration_service.update_iteration(
                    checkpoint_iteration.id,
                    user_id=current_user.id,
                    project_id=project_id,
                    change_kind=change_kind,
                    requirement=data.requirement,
                    revision_note=data.requirement if change_kind == "revision" else None,
                    plan=payload.model_dump(),
                    parent_version_id=base_version.id if base_version else None,
                    summary=text,
                    context_manifest=context_manifest,
                )
            else:
                iteration = await iteration_service.create_iteration(
                    user_id=current_user.id,
                    project_id=project_id,
                    change_kind=change_kind,
                    requirement=data.requirement,
                    revision_note=data.requirement if change_kind == "revision" else None,
                    plan=payload.model_dump(),
                    parent_version_id=base_version.id if base_version else None,
                    summary=text,
                    context_manifest=context_manifest,
                )
            if iteration is None:
                raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
            assignment = agent_orchestrator.assignment_for_requirement(data.requirement)
            # 计划阶段没有代码正文，只展示 provider 真实返回的思考；没有则不写该键。
            narrative = model_narrative.peek()
            message = await _append_message(
                db,
                project_id=project_id,
                user_id=current_user.id,
                role="assistant",
                kind="plan",
                content=text,
                meta={
                    "plan": payload.model_dump(),
                    "model": model,
                    "requirement": data.requirement,
                    "approved": False,
                    "requirement_message_id": latest_user.id if latest_user else None,
                    "iteration_id": iteration.id,
                    "change_kind": change_kind,
                    # 仅在多 Agent 开关打开且存在合法 @mention 时出现。
                    **({"agent_assignment": assignment} if assignment else {}),
                    **({"narrative": narrative} if narrative else {}),
                },
            )
            if not (project.description or "").strip():
                project.description = data.requirement
            await _commit(db)

            response = PlanResponse(
                plan=payload,
                message=_message_out(message),
                model=model,
                iteration_id=iteration.id,
            )

        # 计划已落库，交接记录进入“等待审批”；用户确认后由 outline/artifact 置为已通过。
        if orchestrator.handoffs is not None:
            await orchestrator.handoffs.mark_awaiting_approval()

        if final and ctx is not None:
            await _emit_event(ctx, build_log.DONE, message="计划已生成，等待确认执行。")

    return response


@router.post("/projects/{project_id}/outline", response_model=OutlineResponse)
@_generation_task("outline", _outline_task_payload, _outline_task_summary)
async def outline(
    project_id: int,
    data: OutlineRequest,
    build_id: Optional[str] = Query(default=None, max_length=64),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OutlineResponse:
    """阶段二：确认计划后，先产出界面结构与示例数据。"""
    project = await _load_project(db, project_id, current_user.id)
    base_version = None
    if data.base_version_id is not None:
        base_version = (
            await db.execute(
                select(Studio_versions).where(
                    Studio_versions.id == data.base_version_id,
                    Studio_versions.project_id == project_id,
                    Studio_versions.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if base_version is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    iteration_id = data.iteration_id
    iteration_obj: Optional[StudioIteration] = None
    if data.iteration_id is not None:
        iteration = await StudioIterationsService(db).get_iteration(
            data.iteration_id, user_id=current_user.id, project_id=project_id
        )
        if iteration is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
        iteration_obj = iteration
    elif studio_checkpoints.is_checkpoint_enabled():
        checkpoint_iteration = await _ensure_checkpoint_iteration(
            db,
            user_id=current_user.id,
            project_id=project_id,
            requirement=data.requirement,
            change_kind=_resolve_change_kind(
                data,
                base_version_id=data.base_version_id,
                revision_note=data.requirement,
            ),
            parent_version_id=base_version.id if base_version else None,
        )
        iteration_id = checkpoint_iteration.id if checkpoint_iteration else None
        iteration_obj = checkpoint_iteration
    ctx = await _build_ctx(
        db, project_id=project_id, user_id=current_user.id, build_id=build_id
    )
    await _commit(db)
    run_id = _run_id(build_id)
    parent_contract = artifact_contract.contract_from_version(base_version)
    desired_contract = artifact_contract.contract_from_iteration(iteration_obj)
    if desired_contract is None:
        try:
            desired_contract = artifact_contract.build_contract(
                data.requirement,
                revision_note=data.requirement if data.change_kind in (None, "revision") else "",
                base_version_id=base_version.id if base_version else None,
                parent=parent_contract,
            )
        except (
            artifact_contract.ContractValidationError,
            artifact_contract.ContractIncompleteError,
        ) as exc:
            raise _contract_error(exc) from exc
    try:
        artifact_contract.validate_final_contract(desired_contract)
    except artifact_contract.ContractIncompleteError as exc:
        raise _contract_error(exc) from exc

    async with _BuildStage(
        ctx, "outline", *_STAGE_TEXT["outline"],
        usage_ctx=_usage_ctx(
            db,
            user_id=current_user.id,
            build_id=build_id,
            project_id=project_id,
            iteration_id=iteration_id,
        ),
        requirement=data.requirement,
    ):
        async with user_ai_config.activate_user_provider(
            db, current_user.id, _config_id(data.profile)
        ) as provider:
            orchestrator = _agent_runner(
                db,
                user_id=current_user.id,
                project_id=project_id,
                run_id=run_id,
                provider=studio_ai.get_provider(),
                iteration_id=iteration_id,
            )
            # 用户已确认计划并进入下一阶段：结算等待审批的记录（超时仅审计，不阻断）。
            if orchestrator.handoffs is not None:
                await orchestrator.handoffs.approve_pending()
            payload = None
            change_kind = _resolve_change_kind(
                data,
                base_version_id=data.base_version_id,
                revision_note=data.requirement,
            )
            outline_mode = "full"
            fallback_reason: Optional[str] = None
            # 修改意见入口通常不带计划：退回父版本计划摘要，避免常驻上下文计划为空。
            plan_summary = data.plan_summary or (
                (base_version.plan_summary or "") if base_version else ""
            )
            parent_outline = loads_json(base_version.outline_json) if base_version else None
            allow_full = bool(data.allow_full_rebuild)
            use_patch = (
                change_kind == "revision"
                and base_version is not None
                and isinstance(parent_outline, dict)
                and not allow_full
            )
            if change_kind == "revision" and base_version is not None and allow_full:
                # 用户已确认整页重做：显式走全量，并在清单里保留回退原因。
                outline_mode = "fallback"
                fallback_reason = "requested_fallback"
            elif change_kind == "revision" and base_version is not None and not use_patch:
                # 没有父 Outline 就无法增量：要求用户确认整页重做，不静默全量。
                raise _needs_confirmation(
                    {"type": "full_rebuild", "reason": "parent_outline_missing"},
                    iteration_id=iteration_id,
                )
            try:
                if use_patch:
                    last_patch_error: Optional[Exception] = None
                    patch_audit: List[Dict[str, Any]] = []
                    for attempt in (1, 2):
                        mappings: List[Dict[str, Any]] = []
                        try:
                            raw_patch = await orchestrator.outline_patch(
                                data.requirement,
                                parent_outline,
                                revision_note=plan_summary or data.requirement,
                                profile=data.profile,
                                change_inputs=_context_inputs(
                                    project_name=project.name,
                                    plan_summary=plan_summary,
                                    outline=parent_outline,
                                    parent_html=_version_html(base_version),
                                    feature_contract_labels=_parent_contract_labels(base_version),
                                ),
                                # 第一次允许按名称/标题唯一匹配；失败后第二次要求逐字复用父 key。
                                strict_keys=attempt == 2,
                                failure_reason=str(last_patch_error or ""),
                                artifact_contract=desired_contract.to_payload(),
                            )
                            operations = artifact_patching.validate_outline_patch(
                                parent_outline, raw_patch, data.requirement, audit=mappings
                            )
                            payload = validate_outline_payload(
                                artifact_patching.apply_outline_patch(parent_outline, operations)
                            )
                            outline_mode = "outline_patch"
                            context_manifest = dict(orchestrator.last_context_manifest or {})
                            context_manifest["outline_patch_attempts"] = attempt
                            if mappings:
                                context_manifest["outline_patch_key_mappings"] = mappings
                            patch_audit.append(
                                {"attempt": attempt, "ok": True, "mappings": mappings}
                            )
                            break
                        except (artifact_patching.OutlinePatchError, ValueError) as exc:
                            last_patch_error = exc
                            patch_audit.append(
                                {
                                    "attempt": attempt,
                                    "ok": False,
                                    "error": str(exc),
                                    "mappings": mappings,
                                }
                            )
                            logger.warning("Outline 增量补丁第 %d 次失败：%s", attempt, exc)
                    if payload is None:
                        pending = {
                            "type": "full_rebuild",
                            "reason": f"outline_patch_failed:{last_patch_error}",
                        }
                        if iteration_id is not None:
                            failed_manifest = dict(orchestrator.last_context_manifest or {})
                            failed_manifest["outline_patch_audit"] = patch_audit
                            await StudioIterationsService(db).update_iteration(
                                iteration_id,
                                user_id=current_user.id,
                                project_id=project_id,
                                generation_mode="fallback",
                                context_manifest=_mark_generation(
                                    failed_manifest,
                                    "fallback",
                                    pending["reason"],
                                    stage="outline",
                                    previous=await _previous_iteration_manifest(
                                        db,
                                        iteration_id=iteration_id,
                                        user_id=current_user.id,
                                        project_id=project_id,
                                    ),
                                ),
                            )
                            await _commit(db)
                        raise _needs_confirmation(pending, iteration_id=iteration_id)
                else:
                    raw = await orchestrator.outline(
                        data.requirement,
                        {"summary": plan_summary, "steps": []},
                        profile=data.profile,
                        change_inputs=_context_inputs(
                            project_name=project.name,
                            plan_summary=plan_summary,
                            parent_html=_version_html(base_version),
                            feature_contract_labels=_parent_contract_labels(base_version),
                        ),
                        artifact_contract=desired_contract.to_payload(),
                    )
                    context_manifest = orchestrator.last_context_manifest
            except AppError:
                raise
            except AllProvidersFailedError as exc:
                _log_stage_failure(
                    "outline",
                    exc,
                    user_id=current_user.id,
                    project_id=project_id,
                    build_id=build_id,
                    extra=_providers_summary(exc),
                )
                raise ProviderError(
                    error_codes.STUDIO_OUTLINE_FAILED, details=_provider_details(exc)
                ) from exc
            except Exception as exc:  # noqa: BLE001
                _log_stage_failure(
                    "outline",
                    exc,
                    user_id=current_user.id,
                    project_id=project_id,
                    build_id=build_id,
                )
                raise ProviderError(error_codes.STUDIO_OUTLINE_FAILED) from exc

        if payload is None:
            try:
                payload = validate_outline_payload(raw)
            except ValueError as exc:
                raise ProviderError(
                    error_codes.STUDIO_OUTLINE_INVALID, details={"reason": str(exc)}
                ) from exc
        allow_core_update = False
        if parent_contract is not None:
            for entry in desired_contract.initial_state:
                before = parent_contract.state_entry(entry.key)
                if before is not None and before.value != entry.value and entry.source == "user_explicit":
                    allow_core_update = True
                    break
        try:
            reconciled, _, contract_report = artifact_contract.reconcile_outline_contract(
                payload.model_dump(),
                desired_contract,
                allow_core_update=allow_core_update,
            )
            payload = validate_outline_payload(reconciled)
            context_manifest = dict(context_manifest or {})
            context_manifest["contract"] = artifact_contract.contract_manifest(desired_contract)
            if contract_report.get("overridden"):
                context_manifest["contract"]["overridden_keys"] = contract_report["overridden"]
        except (
            artifact_contract.ContractConflictError,
            artifact_contract.ContractValidationError,
            artifact_contract.ContractIncompleteError,
        ) as exc:
            raise _contract_error(exc) from exc
        if base_version is not None and outline_mode != "outline_patch":
            # 全量重建后把父版本功能并入新 Outline：未明确要求删除的旧功能默认保留。
            before = payload.model_dump()
            merged = feature_contract.merge_parent_features(
                before,
                feature_contract.snapshot_from_version(base_version),
                requirement=data.requirement,
                revision_note=data.requirement,
            )
            after = merged.get("features") or []
            if after != before.get("features"):
                payload = validate_outline_payload(merged)
                context_manifest = dict(context_manifest or {})
                context_manifest["parent_features_merged"] = len(after) - len(
                    before.get("features") or []
                )
        context_manifest = _mark_generation(
            context_manifest,
            outline_mode,
            fallback_reason,
            stage="outline",
            previous=await _previous_iteration_manifest(
                db,
                iteration_id=iteration_id,
                user_id=current_user.id,
                project_id=project_id,
            ),
        )
        if iteration_id is not None:
            await StudioIterationsService(db).update_iteration(
                iteration_id,
                user_id=current_user.id,
                project_id=project_id,
                outline=payload.model_dump(),
                generation_mode=outline_mode,
                context_manifest=context_manifest,
            )
            await _commit(db)
        return OutlineResponse(
            outline=payload,
            model=provider.model if provider is not None else studio_ai.resolve_model(data.profile),
            iteration_id=iteration_id,
            generation_mode=outline_mode,
            outline_mode=outline_mode,
            fallback_reason=fallback_reason,
        )


async def _try_run_preview(
    db: AsyncSession, html: str, version_id: int, user_id: str
) -> Tuple[Optional[str], Dict[str, Any]]:
    """尝试启动沙箱预览；Docker 不可用或失败时返回 (None, 原因)，不抛出。"""
    service = ExecutionService(db)
    try:
        execution = await service.run_html(html, version_id, user_id)
        details = service.last_run_details or {}
        return execution.preview_url, details
    except SandboxUnavailableError as exc:
        logger.warning(
            "沙箱不可用，artifact 已保存但预览未启动：%s details=%s", exc.code, exc.details
        )
        return None, {"reason": exc.message}
    except Exception as exc:  # noqa: BLE001
        logger.warning("启动沙箱预览失败：%s", exc, exc_info=True)
        return None, {"reason": type(exc).__name__}


async def _version_preview_url(
    db: AsyncSession, version: Studio_versions, user_id: str
) -> Optional[str]:
    """优先复用该版本正在运行的沙箱；没有时启动一次新的预览。"""
    running = await db.scalar(
        select(Execution)
        .where(
            Execution.user_id == user_id,
            Execution.version_id == version.id,
            Execution.status == "running",
            Execution.expires_at > datetime.now(timezone.utc),
        )
        .order_by(Execution.id.desc())
        .limit(1)
    )
    if running is not None and running.preview_url:
        return running.preview_url
    preview_url, _ = await _try_run_preview(db, _version_html(version) or "", version.id, user_id)
    return preview_url


async def _run_acceptance_gate(
    db: AsyncSession,
    *,
    ctx: Optional[Dict[str, Any]],
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    version: Studio_versions,
    base_version: Optional[Studio_versions],
    requirement: str,
    revision_note: Optional[str],
    preview_url: Optional[str],
    confirm: bool,
    outline: Optional[Dict[str, Any]] = None,
    contract: Optional[Any] = None,
    attempt: int = 1,
    retry_of_report_id: Optional[int] = None,
    remove_assertion_ids: Optional[List[str]] = None,
    confirm_assertion_removal: bool = False,
    assertion_completer: Optional[Callable[[], Awaitable[Any]]] = None,
    manual_edit: bool = False,
) -> acceptance.GateOutcome:
    """执行行为验收；状态写回版本，SSE 只追加一行 log 摘要。"""

    async def parent_loader(parent: Studio_versions) -> Optional[str]:
        return await _version_preview_url(db, parent, user_id)

    outcome = await acceptance.evaluate(
        db,
        user_id=user_id,
        project_id=project_id,
        iteration_id=iteration_id,
        version=version,
        base_version=base_version,
        requirement=requirement,
        revision_note=revision_note or "",
        preview_url=preview_url,
        parent_preview_loader=parent_loader,
        confirm=confirm,
        outline=outline,
        contract=contract,
        attempt=attempt,
        retry_of_report_id=retry_of_report_id,
        remove_assertion_ids=remove_assertion_ids or [],
        confirm_assertion_removal=confirm_assertion_removal,
        assertion_completer=assertion_completer,
        manual_edit=manual_edit,
    )
    if outcome.status != acceptance.STATUS_SKIPPED:
        version.acceptance_status = outcome.status
        passed = sum(1 for item in outcome.results if item.passed)
        await _emit_event(
            ctx,
            build_log.LOG,
            message=outcome.summary,
            data={
                "acceptance_status": outcome.status,
                "passed": passed,
                "total": len(outcome.results),
                "report_id": outcome.report_id,
                "reason": outcome.reason,
                "attempt": outcome.attempts,
            },
        )
    return outcome


async def _retry_acceptance_with_evidence(
    db: AsyncSession,
    *,
    ctx: Optional[Dict[str, Any]],
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    version: Studio_versions,
    base_version: Optional[Studio_versions],
    requirement: str,
    revision_note: Optional[str],
    outline: Optional[Dict[str, Any]],
    outcome: acceptance.GateOutcome,
    regenerate: Callable[[str], Awaitable[Optional[str]]],
    remove_assertion_ids: Optional[List[str]] = None,
    confirm_assertion_removal: bool = False,
    assertion_completer: Optional[Callable[[], Awaitable[Any]]] = None,
    contract: Optional[Any] = None,
) -> acceptance.GateOutcome:
    """失败后把最小证据回注生成链路并重试一次；重试不改变失败语义。

    ``regenerate`` 由各生成入口提供：接收含证据的需求文本，返回新的 HTML；
    无法重新生成时返回 None，此时保留首轮失败结论。
    """
    if outcome.status != acceptance.STATUS_FAILED:
        return outcome
    if acceptance.retry_limit() < 1:
        return outcome
    evidence = acceptance.retry_evidence_text(outcome.results)
    if not evidence:
        return outcome

    await _emit_event(
        ctx,
        build_log.LOG,
        message="行为验收未通过，正在把失败证据回注生成链路并自动重试一次",
        data={
            "acceptance_status": acceptance.STATUS_FAILED,
            "report_id": outcome.report_id,
            "retry": 1,
        },
    )
    try:
        html = await regenerate(acceptance.with_evidence(requirement, evidence))
    except Exception as exc:  # noqa: BLE001 - 重试失败不得覆盖首轮验收结论
        _log_stage_failure(
            "artifact",
            exc,
            user_id=user_id,
            project_id=project_id,
            build_id=(ctx or {}).get("build_id"),
            attempt=2,
            extra="retry_after_acceptance_failure",
        )
        return outcome
    if not html:
        return outcome
    try:
        retried_html = validate_artifact_html(html)
    except ValueError:
        logger.warning("验收重试产物未通过 HTML 校验，保留首轮失败结论")
        return outcome

    preview_url, _ = await _try_run_preview(db, retried_html, version.id, user_id)
    if not acceptance_runner.is_local_url(preview_url):
        logger.warning("验收重试的预览不可用，保留首轮失败结论")
        return outcome
    # 只有重试产物确实可以预览时才替换版本正文，避免留下未被任何报告覆盖的 HTML。
    outcome_html = _version_html(version)
    _write_version_html(version, retried_html)
    retried = await _run_acceptance_gate(
        db,
        ctx=ctx,
        user_id=user_id,
        project_id=project_id,
        iteration_id=iteration_id,
        version=version,
        base_version=base_version,
        requirement=requirement,
        revision_note=revision_note,
        preview_url=preview_url,
        confirm=False,
        outline=outline,
        contract=contract,
        attempt=outcome.attempts + 1,
        retry_of_report_id=outcome.report_id,
        remove_assertion_ids=remove_assertion_ids,
        confirm_assertion_removal=confirm_assertion_removal,
        assertion_completer=assertion_completer,
    )
    if retried.status == acceptance.STATUS_UNVERIFIED:
        # 重试本身未能执行（如浏览器不可用）时，不把首轮“已判定失败”降级为可确认。
        version.acceptance_status = acceptance.STATUS_FAILED
        if outcome_html is not None:
            _write_version_html(version, outcome_html)
        return outcome
    retried.retried = True
    if retried.status == acceptance.STATUS_PASSED:
        retried.summary = f"{retried.summary}（失败证据重试后）"
    return retried


async def _record_repair_attempt(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    version_id: Optional[int],
    base_report_id: Optional[int],
    round_no: int,
    plan: acceptance_repair.RepairPlan,
    status: str,
    result_report_id: Optional[int] = None,
    reason: Optional[str] = None,
) -> AcceptanceRepair:
    """落一条定向修复尝试审计；plan 只含定位结论与最小证据，不含 HTML。"""
    row = AcceptanceRepair(
        user_id=user_id,
        project_id=project_id,
        iteration_id=iteration_id,
        version_id=version_id,
        base_report_id=base_report_id,
        round=max(1, int(round_no)),
        target=plan.target,
        status=status,
        plan_json=json.dumps(plan.to_dict(), ensure_ascii=False),
        result_report_id=result_report_id,
        reason=(reason or "")[:200] or None,
    )
    db.add(row)
    await db.flush()
    return row


def _repair_reason(exc: Exception) -> str:
    text = str(exc).strip()
    return (text or type(exc).__name__)[:200]


async def _repair_acceptance_with_directed_patches(
    db: AsyncSession,
    *,
    ctx: Optional[Dict[str, Any]],
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    version: Studio_versions,
    base_version: Optional[Studio_versions],
    requirement: str,
    revision_note: Optional[str],
    outline: Optional[Dict[str, Any]],
    outcome: acceptance.GateOutcome,
    patch_generator: Callable[[acceptance_repair.RepairPlan], Awaitable[Any]],
    remove_assertion_ids: Optional[List[str]] = None,
    confirm_assertion_removal: bool = False,
    assertion_completer: Optional[Callable[[], Awaitable[Any]]] = None,
    contract: Optional[Any] = None,
) -> acceptance.GateOutcome:
    """Phase 20：失败后先做有限轮定向样式/脚本/区块修复，每轮重跑 Phase 19 验收。

    只替换目标块内部内容；无法定位、补丁非法、越界或应用失败时立即停止，
    把首轮失败结论交给既有整页重试，不产生“假成功”版本。
    定向轮次由 ``STUDIO_ACCEPTANCE_REPAIR_ROUNDS`` 控制，默认且最多 2 轮。
    """
    if outcome.status != acceptance.STATUS_FAILED:
        return outcome
    rounds = acceptance_repair.repair_rounds()
    if rounds < 1:
        return outcome

    current = outcome
    current_html = _version_html(version)
    for round_no in range(1, rounds + 1):
        plan = acceptance_repair.plan_repair(current_html, current.results)
        if not plan.directed:
            # 无法定向（或仅区块级，本批不执行）：记录计划后交给既有整页重试。
            await _record_repair_attempt(
                db,
                user_id=user_id,
                project_id=project_id,
                iteration_id=iteration_id,
                version_id=version.id,
                base_report_id=current.report_id,
                round_no=round_no,
                plan=plan,
                status=acceptance_repair.STATUS_SKIPPED,
                reason=plan.reason,
            )
            break

        row = await _record_repair_attempt(
            db,
            user_id=user_id,
            project_id=project_id,
            iteration_id=iteration_id,
            version_id=version.id,
            base_report_id=current.report_id,
            round_no=round_no,
            plan=plan,
            status=acceptance_repair.STATUS_PLANNED,
        )
        await _emit_event(
            ctx,
            build_log.LOG,
            message=(
                f"行为验收未通过，正在按修复计划定向修改 {plan.target} 块"
                f"（第 {round_no}/{rounds} 轮）"
            ),
            data={
                "acceptance_status": acceptance.STATUS_FAILED,
                "repair_target": plan.target,
                "repair_round": round_no,
                "repair_reason": plan.reason,
                "report_id": current.report_id,
            },
        )
        try:
            raw_patch = await patch_generator(plan)
        except Exception as exc:  # noqa: BLE001 - 补丁生成失败必须回退整页重做
            row.status = acceptance_repair.STATUS_GENERATION_FAILED
            row.reason = _repair_reason(exc)
            logger.warning("定向修复补丁生成失败，回退整页重做：%s", exc)
            break
        try:
            patch = acceptance_repair.parse_patch(raw_patch, plan.target, plan)
        except acceptance_repair.RepairPatchError as exc:
            row.status = acceptance_repair.STATUS_INVALID_PATCH
            row.reason = _repair_reason(exc)
            logger.warning("定向修复补丁不可用，回退整页重做：%s", exc)
            break
        try:
            repaired_html = acceptance_repair.apply_patch(current_html, patch, plan)
        except acceptance_repair.RepairApplyError as exc:
            row.status = acceptance_repair.STATUS_APPLY_FAILED
            row.reason = _repair_reason(exc)
            logger.warning("定向修复补丁应用失败，回退整页重做：%s", exc)
            break

        row.status = acceptance_repair.STATUS_APPLIED
        preview_url, _ = await _try_run_preview(db, repaired_html, version.id, user_id)
        if not acceptance_runner.is_local_url(preview_url):
            row.status = acceptance_repair.STATUS_NO_PREVIEW
            row.reason = "preview_unavailable"
            logger.warning("定向修复后的预览不可用，保留上一轮结论")
            break

        previous_html = _version_html(version)
        _write_version_html(version, repaired_html)

        async def fixed_assertions() -> Any:
            """复验沿用首轮已确定的“新增”断言，避免再次调用模型改变断言集。"""
            return [item for item in current.assertions if item.origin == "new"]

        repaired_outcome = await _run_acceptance_gate(
            db,
            ctx=ctx,
            user_id=user_id,
            project_id=project_id,
            iteration_id=iteration_id,
            version=version,
            base_version=base_version,
            requirement=requirement,
            revision_note=revision_note,
            preview_url=preview_url,
            confirm=False,
            outline=outline,
            contract=contract,
            attempt=current.attempts + 1,
            retry_of_report_id=current.report_id,
            remove_assertion_ids=remove_assertion_ids,
            confirm_assertion_removal=confirm_assertion_removal,
            assertion_completer=fixed_assertions,
        )
        row.result_report_id = repaired_outcome.report_id
        if repaired_outcome.status == acceptance.STATUS_UNVERIFIED:
            # 定向修改后的复验未能执行：不把“已判定失败”降级为可确认，
            # 也不保留一份没有任何报告覆盖的 HTML。
            version.acceptance_status = acceptance.STATUS_FAILED
            if previous_html is not None:
                _write_version_html(version, previous_html)
            row.status = acceptance_repair.STATUS_UNVERIFIED
            row.reason = repaired_outcome.reason
            break
        row.status = repaired_outcome.status
        row.reason = repaired_outcome.reason
        current = repaired_outcome
        current_html = _version_html(version)
        if repaired_outcome.status != acceptance.STATUS_FAILED:
            break
    return current


@router.post("/projects/{project_id}/artifact", response_model=BuildResponse)
@_generation_task("artifact", _artifact_task_payload, _artifact_task_summary)
async def artifact(
    project_id: int,
    data: ArtifactRequest,
    build_id: Optional[str] = Query(default=None, max_length=64),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BuildResponse:
    """阶段三：产出真正可运行的单文件应用，并保存为新版本。"""
    project = await _load_project(db, project_id, current_user.id)
    ctx = await _build_ctx(
        db, project_id=project_id, user_id=current_user.id, build_id=build_id
    )
    await _commit(db)
    run_id = _run_id(build_id)

    base_version = None
    if data.base_version_id is not None:
        result = await db.execute(select(Studio_versions).where(
            Studio_versions.id == data.base_version_id,
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == current_user.id,
        ))
        base_version = result.scalar_one_or_none()
        if base_version is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)

    change_kind = _resolve_change_kind(
        data,
        base_version_id=data.base_version_id,
        revision_note=data.revision_note,
    )
    # checkpoint 开启时提前绑定 Iteration，产物/恢复步骤都归属同一个变更单。
    iteration_id = data.iteration_id
    if iteration_id is None and studio_checkpoints.is_checkpoint_enabled():
        checkpoint_iteration = await _ensure_checkpoint_iteration(
            db,
            user_id=current_user.id,
            project_id=project_id,
            requirement=data.requirement,
            change_kind=change_kind,
            parent_version_id=base_version.id if base_version else None,
        )
        iteration_id = checkpoint_iteration.id if checkpoint_iteration else None
    requested_mode = (
        data.generation_mode if data.generation_mode in GENERATION_MODES else None
    )
    generation_mode = requested_mode or "full"
    fallback_reason: Optional[str] = None
    parent_contract = artifact_contract.contract_from_version(base_version)
    outline_dict = data.outline.model_dump()
    desired_contract = artifact_contract.contract_from_payload(data.contract)
    if desired_contract is None:
        try:
            built_contract = artifact_contract.build_contract(
                data.requirement,
                revision_note=data.revision_note or "",
                base_version_id=base_version.id if base_version else None,
                parent=parent_contract,
            )
            # 需求本身能识别应用类型时以需求为准；否则沿用页面结构里的契约，
            # 兼容“只改文案/只改布局”的旧请求。
            desired_contract = (
                built_contract
                if built_contract.app.type != "generic" or built_contract.initial_state
                else (
                    artifact_contract.contract_from_outline(outline_dict)
                    or built_contract
                )
            )
        except (
            artifact_contract.ContractValidationError,
            artifact_contract.ContractIncompleteError,
        ) as exc:
            raise _contract_error(exc) from exc
    try:
        artifact_contract.validate_final_contract(desired_contract)
        allow_core_update = False
        if parent_contract is not None:
            for entry in desired_contract.initial_state:
                before = parent_contract.state_entry(entry.key)
                if before is not None and before.value != entry.value and entry.source == "user_explicit":
                    allow_core_update = True
                    break
        reconciled, _, contract_report = artifact_contract.reconcile_outline_contract(
            outline_dict,
            desired_contract,
            allow_core_update=allow_core_update,
        )
        data.outline = data.outline.model_copy(update={"contract": reconciled["contract"]})
    except (
        artifact_contract.ContractConflictError,
        artifact_contract.ContractValidationError,
        artifact_contract.ContractIncompleteError,
    ) as exc:
        raise _contract_error(exc) from exc
    #: 审计以真正落库的契约为准（reconcile 可能补默认字段）。
    contract_for_revision = (
        artifact_contract.contract_from_payload(data.outline.contract) or desired_contract
    )

    preview_url: Optional[str] = None
    preview_details: Dict[str, Any] = {}
    version_tag: Optional[str] = None
    response: Optional[BuildResponse] = None
    replay_response: Optional[BuildResponse] = None
    feature_snapshot: Optional[Dict[str, Any]] = None
    feature_coverage: Optional[Dict[str, Any]] = None
    pending_confirmation: Optional[Dict[str, Any]] = None

    async with _BuildStage(
        ctx, "artifact", *_STAGE_TEXT["artifact"],
        usage_ctx=_usage_ctx(
            db,
            user_id=current_user.id,
            build_id=build_id,
            project_id=project_id,
            iteration_id=iteration_id,
        ),
        requirement=data.requirement,
    ):
        async with user_ai_config.activate_user_provider(
            db, current_user.id, _config_id(data.profile)
        ) as provider:
            orchestrator = _agent_runner(
                db,
                user_id=current_user.id,
                project_id=project_id,
                run_id=run_id,
                provider=studio_ai.get_provider(),
                iteration_id=iteration_id,
            )
            # 直接进入产物阶段时同样结算审批；已有 outline 结算过则此处为空操作。
            if orchestrator.handoffs is not None:
                await orchestrator.handoffs.approve_pending()
            try:
                generated = await _generate_artifact(
                    orchestrator,
                    project_name=project.name,
                    requirement=data.requirement,
                    plan_summary=data.plan_summary,
                    outline=data.outline.model_dump(),
                    profile=data.profile,
                    base_version=base_version,
                    change_kind=change_kind,
                    requested_mode=requested_mode,
                    revision_note=data.revision_note,
                    contract=desired_contract,
                )
            except AppError:
                raise
            except AllProvidersFailedError as exc:
                _log_stage_failure(
                    "artifact",
                    exc,
                    user_id=current_user.id,
                    project_id=project_id,
                    build_id=build_id,
                    extra=_providers_summary(exc),
                )
                raise ProviderError(
                    error_codes.STUDIO_ARTIFACT_FAILED, details=_provider_details(exc)
                ) from exc
            except Exception as exc:  # noqa: BLE001
                _log_stage_failure(
                    "artifact",
                    exc,
                    user_id=current_user.id,
                    project_id=project_id,
                    build_id=build_id,
                )
                raise ProviderError(error_codes.STUDIO_ARTIFACT_FAILED) from exc
            artifact_html = generated["html"]
            generation_mode = generated["generation_mode"]
            fallback_reason = generated["fallback_reason"]
            context_manifest = dict(generated["context_manifest"] or {})
            context_manifest["contract"] = artifact_contract.contract_manifest(desired_contract)
            if contract_report.get("overridden"):
                context_manifest["contract"]["overridden_keys"] = contract_report["overridden"]
            pending_confirmation = generated["pending_confirmation"]
            model = provider.model if provider is not None else "mock-fixed-v1"
            if pending_confirmation is None:
                # 分节补丁失败时没有可发布产物，不能把未落地的 Outline 差异
                # 误判成功能移除；与 /changes 路径保持一致。
                feature_snapshot, feature_coverage = await _check_feature_contract(
                    orchestrator,
                    requirement=data.requirement,
                    revision_note=data.revision_note,
                    outline=data.outline.model_dump(),
                    base_version=base_version,
                    contract=desired_contract,
                )

        if pending_confirmation is not None or feature_contract.requires_confirmation(
            feature_coverage, user_confirmed=data.confirm_feature_removal
        ):
            pending = pending_confirmation or {
                "type": "feature_removal",
                "removed": [
                    str(item.get("label") or "")
                    for item in (feature_coverage or {}).get("unexplained_removals") or []
                ],
            }
            iteration_id = await _persist_pending_iteration(
                db,
                user_id=current_user.id,
                project_id=project_id,
                iteration_id=iteration_id,
                change_kind=change_kind,
                generation_mode=generation_mode,
                requirement=data.requirement,
                revision_note=data.revision_note,
                plan_summary=data.plan_summary,
                outline=data.outline.model_dump(),
                parent_version_id=base_version.id if base_version else None,
                feature_snapshot=feature_snapshot,
                feature_coverage=feature_coverage,
                manifest=_mark_generation(
                    context_manifest,
                    generation_mode,
                    fallback_reason,
                    previous=await _previous_iteration_manifest(
                        db,
                        iteration_id=iteration_id,
                        user_id=current_user.id,
                        project_id=project_id,
                    ),
                    outline_mode=data.outline_mode,
                ),
                pending=pending,
            )
            raise _needs_confirmation(pending, iteration_id=iteration_id)
        if data.confirm_feature_removal and feature_coverage is not None:
            if feature_coverage.get("action") not in ("pass", "confirmed"):
                feature_contract.mark_user_confirmed(feature_coverage)

        try:
            artifact_html = validate_artifact_html(artifact_html)
        except ValueError as exc:
            await orchestrator.mark_failed(
                "artifact", error_code=error_codes.STUDIO_ARTIFACT_INVALID
            )
            raise ProviderError(
                error_codes.STUDIO_ARTIFACT_INVALID, details={"reason": str(exc)}
            ) from exc
        await _emit_review(ctx, orchestrator, artifact_html, source="artifact")
        project = await _load_project(db, project_id, current_user.id)
        plans = (await db.execute(select(Studio_messages).where(
            Studio_messages.project_id == project_id,
            Studio_messages.user_id == current_user.id,
            Studio_messages.kind == "plan",
        ).order_by(Studio_messages.id.desc()))).scalars().all()
        plan_message = next((row for row in plans if _parse_meta(row.meta).get("requirement") == data.requirement and
            _plan_request_text(_parse_meta(row.meta).get("plan", {})) == data.plan_summary), None)
        if plan_message and _parse_meta(plan_message.meta).get("approved"):
            version_id = _parse_meta(plan_message.meta).get("version_id")
            saved = (await db.execute(select(Studio_versions).where(
                Studio_versions.id == version_id,
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
            ))).scalar_one()
            builds = (await db.execute(select(Studio_messages).where(
                Studio_messages.project_id == project_id,
                Studio_messages.user_id == current_user.id,
                Studio_messages.kind == "build",
            ))).scalars().all()
            saved_message = next(row for row in builds if _parse_meta(row.meta).get("version_id") == version_id)
            preview_url, preview_details = await _try_run_preview(
                db, _version_html(saved) or "", saved.id, current_user.id
            )
            version_tag = saved.tag
            await orchestrator.attach_version(saved.id)
            replay_response = BuildResponse(
                project=await _summary(db, project),
                version=VersionSummary(
                    id=saved.id,
                    internal_version_no=saved.internal_version_no,
                    label=saved.label,
                    created_at=saved.created_at,
                    tag=saved.tag,
                    change_kind=saved.change_kind,
                ),
                message=_message_out(saved_message),
                outline_title=data.outline.title,
                artifact_html=_version_html(saved) or "",
                preview_url=preview_url,
                iteration_id=saved.iteration_id,
            )
        else:
            latest = await db.scalar(
                select(func.max(Studio_versions.internal_version_no)).where(
                    Studio_versions.project_id == project_id,
                    Studio_versions.user_id == current_user.id,
                )
            )
            next_no = int(latest or 0) + 1
            title = data.outline.title or "原型"
            label = title
            if base_version:
                label += f"（迭代自 {_public_version_ref(base_version)}）"
            plan_summary = data.plan_summary or (base_version.plan_summary if base_version else "")
            iterations = StudioIterationsService(db)
            iteration_fields = {
                "change_kind": change_kind,
                "generation_mode": generation_mode,
                "requirement": data.requirement,
                "revision_note": data.revision_note,
                "plan": {"summary": plan_summary, "steps": []},
                "outline": data.outline.model_dump(),
                "parent_version_id": base_version.id if base_version else None,
                "summary": label,
            }
            if feature_snapshot is not None:
                iteration_fields["feature_snapshot"] = {
                    "snapshot": feature_snapshot,
                    "coverage": feature_coverage,
                }
            if context_manifest or feature_coverage is not None:
                manifest = _mark_generation(
                    context_manifest,
                    generation_mode,
                    fallback_reason,
                    previous=await _previous_iteration_manifest(
                        db,
                        iteration_id=iteration_id,
                        user_id=current_user.id,
                        project_id=project_id,
                    ),
                    outline_mode=data.outline_mode,
                )
                if feature_coverage is not None:
                    manifest["feature_contract"] = feature_coverage
                iteration_fields["context_manifest"] = manifest
            if iteration_id is not None:
                iteration = await iterations.update_iteration(
                    iteration_id,
                    user_id=current_user.id,
                    project_id=project_id,
                    **iteration_fields,
                )
                if iteration is None:
                    raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
            else:
                iteration = await iterations.create_iteration(
                    user_id=current_user.id,
                    project_id=project_id,
                    **iteration_fields,
                )

            version = Studio_versions(
                user_id=current_user.id,
                project_id=project_id,
                internal_version_no=next_no,
                label=label,
                plan_summary=plan_summary,
                **version_fields(iteration),
            )
            # 2.0：产物写入 Git（commit + tag + 当前 ref），数据库只存快照元数据。
            snapshot_fields = _commit_artifact_to_git(
                current_user.id, project_id, artifact_html
            )
            for field, value in snapshot_fields.items():
                setattr(version, field, value)
            version.snapshot_state = "ready"
            version.feature_snapshot = dumps_json(feature_snapshot)
            db.add(version)
            await db.flush()
            await iterations.set_result_version(
                iteration.id, version.id, user_id=current_user.id, project_id=project_id
            )
            await _record_contract_revision(
                db,
                user_id=current_user.id,
                project_id=project_id,
                version_id=version.id,
                iteration_id=iteration.id,
                source=contract_revision.SOURCE_GENERATION,
                actor=contract_revision.ACTOR_GENERATOR,
                parent=parent_contract,
                current=contract_for_revision,
            )
            await orchestrator.attach_version(version.id)

            # 优先展示 provider 真实思考；没有思考时退回 Outline 的功能描述（同为模型输出）。
            narrative = model_narrative.peek() or model_narrative.from_outline(
                data.outline.model_dump()
            )
            message = await _append_message(
                db,
                project_id=project_id,
                user_id=current_user.id,
                role="assistant",
                kind="build",
                content=f"已生成「{title}」的可运行内容（草稿，存为版本后才有版本标识）。"
                + feature_contract.warning_text(feature_coverage),
                meta={
                    "version_id": version.id,
                    "tag": version.tag,
                    "title": title,
                    "sections": [section.get("name") for section in data.outline.sections],
                    "interactions": data.outline.interactions,
                    "model": model,
                    "base_version_id": data.base_version_id,
                    "iteration_id": iteration.id,
                    "change_kind": change_kind,
                    "generation_mode": generation_mode,
                    "fallback_reason": fallback_reason,
                    **({"narrative": narrative} if narrative else {}),
                },
            )

            async def regenerate(evidence_requirement: str) -> Optional[str]:
                """失败证据重试：复用同一生成入口，只改需求文本。"""
                async with user_ai_config.activate_user_provider(
                    db, current_user.id, _config_id(data.profile)
                ):
                    retry_orchestrator = _agent_runner(
                        db,
                        user_id=current_user.id,
                        project_id=project_id,
                        run_id=run_id,
                        provider=studio_ai.get_provider(),
                        iteration_id=iteration.id,
                    )
                    if retry_orchestrator.handoffs is not None:
                        await retry_orchestrator.handoffs.approve_pending()
                    regenerated = await _generate_artifact(
                        retry_orchestrator,
                        project_name=project.name,
                        requirement=evidence_requirement,
                        plan_summary=data.plan_summary,
                        outline=data.outline.model_dump(),
                        profile=data.profile,
                        base_version=base_version,
                        change_kind=change_kind,
                        requested_mode=requested_mode,
                        revision_note=data.revision_note,
                        contract=desired_contract,
                    )
                if regenerated["pending_confirmation"] is not None:
                    return None
                return regenerated["html"]

            async def complete_assertions():
                """确定性规则为空时，用当前 provider 补全断言（受控 provider 可离线）。"""
                async with user_ai_config.activate_user_provider(
                    db, current_user.id, _config_id(data.profile)
                ):
                    return await studio_ai.get_provider().assertions(
                        data.requirement,
                        revision_note=data.revision_note or "",
                        parent_features=_parent_contract_labels(base_version),
                        outline=data.outline.model_dump(),
                        profile=data.profile,
                    )

            async def repair_patch(plan: acceptance_repair.RepairPlan) -> Any:
                """Phase 20：只把失败证据与目标块送给 provider，不注入整页 HTML。"""
                async with user_ai_config.activate_user_provider(
                    db, current_user.id, _config_id(data.profile)
                ):
                    return await studio_ai.get_provider().repair_patch(
                        data.requirement,
                        target=plan.target,
                        failed=plan.failed_evidence,
                        parent_block=plan.parent_block,
                        allowed_scope=plan.allowed_scope,
                        plan_reason=plan.reason,
                        selectors=plan.selectors,
                        section_key=plan.section_key or "",
                        block_index=plan.block_index,
                        block_id=plan.block_id or "",
                        revision_note=data.revision_note or "",
                        profile=data.profile,
                    )

            if acceptance.enabled():
                preview_url, preview_details = await _try_run_preview(
                    db, artifact_html, version.id, current_user.id
                )
                gate_outcome = await _run_acceptance_gate(
                    db,
                    ctx=ctx,
                    user_id=current_user.id,
                    project_id=project_id,
                    iteration_id=iteration.id,
                    version=version,
                    base_version=base_version,
                    requirement=data.requirement,
                    revision_note=data.revision_note,
                    preview_url=preview_url,
                    confirm=data.confirm_acceptance,
                    outline=data.outline.model_dump(),
                    contract=desired_contract,
                    remove_assertion_ids=data.remove_assertion_ids,
                    confirm_assertion_removal=data.confirm_assertion_removal,
                    assertion_completer=complete_assertions,
                )
                gate_outcome = await _repair_acceptance_with_directed_patches(
                    db,
                    ctx=ctx,
                    user_id=current_user.id,
                    project_id=project_id,
                    iteration_id=iteration.id,
                    version=version,
                    base_version=base_version,
                    requirement=data.requirement,
                    revision_note=data.revision_note,
                    outline=data.outline.model_dump(),
                    outcome=gate_outcome,
                    patch_generator=repair_patch,
                    remove_assertion_ids=data.remove_assertion_ids,
                    confirm_assertion_removal=data.confirm_assertion_removal,
                    assertion_completer=complete_assertions,
                    contract=desired_contract,
                )
                gate_outcome = await _retry_acceptance_with_evidence(
                    db,
                    ctx=ctx,
                    user_id=current_user.id,
                    project_id=project_id,
                    iteration_id=iteration.id,
                    version=version,
                    base_version=base_version,
                    requirement=data.requirement,
                    revision_note=data.revision_note,
                    outline=data.outline.model_dump(),
                    outcome=gate_outcome,
                    regenerate=regenerate,
                    remove_assertion_ids=data.remove_assertion_ids,
                    confirm_assertion_removal=data.confirm_assertion_removal,
                    assertion_completer=complete_assertions,
                    contract=desired_contract,
                )
                context_manifest = _attach_contract_audit(
                    context_manifest, desired_contract, gate_outcome
                )
                if gate_outcome.blocked:
                    await _commit(db)
                    raise acceptance.gate_error(gate_outcome)
                artifact_html = _version_html(version) or artifact_html

            if plan_message:
                meta = _parse_meta(plan_message.meta)
                meta.update(approved=True, version_id=version.id)
                plan_message.meta = json.dumps(meta, ensure_ascii=False)
            project.current_version = next_no
            project.preview_ready = True
            await _commit(db)

            if not acceptance.enabled():
                preview_url, preview_details = await _try_run_preview(
                    db, artifact_html, version.id, current_user.id
                )
            version_tag = version.tag
            response = BuildResponse(
                project=await _summary(db, project),
                version=VersionSummary(
                    id=version.id,
                    internal_version_no=version.internal_version_no,
                    label=version.label,
                    created_at=version.created_at,
                    acceptance_status=version.acceptance_status,
                    tag=version.tag,
                    change_kind=version.change_kind,
                ),
                message=_message_out(message),
                outline_title=title,
                artifact_html=artifact_html,
                preview_url=preview_url,
                iteration_id=iteration.id,
                generation_mode=generation_mode,
                fallback_reason=fallback_reason,
            )
    final = replay_response or response
    assert final is not None
    await _emit_delivery(
        ctx,
        html=final.artifact_html,
        preview_url=preview_url,
        preview_details=preview_details,
        version_tag=version_tag,
    )
    return final


@router.post("/projects/{project_id}/artifact/edit", response_model=BuildResponse)
async def edit_artifact(
    project_id: int,
    data: EditArtifactRequest,
    build_id: Optional[str] = Query(default=None, max_length=64),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BuildResponse:
    """阶段三·编辑：直接修改产物源码，保存为新版本并重跑预览。"""
    project = await _load_project(db, project_id, current_user.id)
    ctx = await _build_ctx(
        db, project_id=project_id, user_id=current_user.id, build_id=build_id
    )
    await _commit(db)

    preview_url: Optional[str] = None
    preview_details: Dict[str, Any] = {}
    version_tag: Optional[str] = None
    response: Optional[BuildResponse] = None

    async with _BuildStage(
        ctx, "artifact", "开始保存编辑", "编辑已保存",
        usage_ctx=_usage_ctx(
            db, user_id=current_user.id, build_id=build_id, project_id=project_id
        ),
    ):
        try:
            html = validate_artifact_html(data.html)
        except ValueError as exc:
            raise ValidationError(
                error_codes.ARTIFACT_INVALID, details={"reason": str(exc)}
            ) from exc
        # N2：手动编辑先安全扫描（默认 warn 只记录；block 开关命中三类才拒绝）。
        security_report = _manual_edit_security(html)

        base_version = None
        if project.current_version:
            base_version = (await db.execute(select(Studio_versions).where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
                Studio_versions.internal_version_no == project.current_version,
            ))).scalar_one_or_none()

        desired_contract, patch_changes = _apply_manual_contract_patch(data, base_version)
        current_title = "手动编辑"
        if base_version and base_version.label:
            tail = base_version.label.split("·", 1)[-1].strip() if "·" in base_version.label else base_version.label
            tail = tail.split("（")[0].strip()
            current_title = tail or current_title

        latest_no = await db.scalar(
            select(func.max(Studio_versions.internal_version_no)).where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
            )
        )
        next_no = int(latest_no or 0) + 1

        note = data.note.strip()
        label = current_title
        if note:
            label += f" · {note}"

        change_kind = "manual_edit"
        manual_outline = loads_json(base_version.outline_json) if base_version else None
        if desired_contract is not None:
            # 契约是版本元数据：手动编辑无 patch 时原样继承，有 patch 时写回新契约。
            manual_outline = dict(manual_outline or {})
            manual_outline["contract"] = desired_contract.to_payload()
        manual_snapshot = (
            feature_contract.build_snapshot(manual_outline, desired_contract)
            if isinstance(manual_outline, dict)
            else None
        )
        iterations = StudioIterationsService(db)
        iteration = await iterations.create_iteration(
            user_id=current_user.id,
            project_id=project_id,
            change_kind=change_kind,
            generation_mode="full",
            requirement=note or "手动编辑源码",
            revision_note=note or None,
            plan={"summary": base_version.plan_summary if base_version else "", "steps": []},
            outline=manual_outline,
            parent_version_id=base_version.id if base_version else None,
            summary=label,
            feature_snapshot=(
                {"snapshot": manual_snapshot, "coverage": None}
                if manual_snapshot is not None
                else None
            ),
        )

        version = Studio_versions(
            user_id=current_user.id,
            project_id=project_id,
            internal_version_no=next_no,
            label=label,
            plan_summary=base_version.plan_summary if base_version else "",
            **version_fields(iteration),
        )
        # 版本行存原始快照清单；Iteration 存 {"snapshot","coverage"} 包装。
        version.feature_snapshot = dumps_json(manual_snapshot)
        # 2.0：正文写入 Git（commit + tag + 当前 ref），数据库只存快照元数据。
        snapshot_fields = _commit_artifact_to_git(
            current_user.id, project_id, html
        )
        for field, value in snapshot_fields.items():
            setattr(version, field, value)
        version.snapshot_state = "ready"
        version.manual_edit_security_json = dumps_json(security_report)
        db.add(version)
        await db.flush()
        await iterations.set_result_version(
            iteration.id, version.id, user_id=current_user.id, project_id=project_id
        )
        await _record_contract_revision(
            db,
            user_id=current_user.id,
            project_id=project_id,
            version_id=version.id,
            iteration_id=iteration.id,
            source=contract_revision.SOURCE_MANUAL_EDIT,
            actor=contract_revision.ACTOR_USER,
            parent=None,
            current=None,
            changes=patch_changes,
        )

        message = await _append_message(
            db,
            project_id=project_id,
            user_id=current_user.id,
            role="assistant",
            kind="build",
            content=f"已手动编辑产物并提交为草稿 {label}。",
            meta={
                "version_id": version.id,
                "tag": version.tag,
                "title": current_title,
                "model": "manual-edit",
                "iteration_id": iteration.id,
                "change_kind": change_kind,
                "generation_mode": "full",
                "revision_note": note or None,
            },
        )

        if acceptance.enabled():
            preview_url, preview_details = await _try_run_preview(
                db, html, version.id, current_user.id
            )
            gate_outcome = await _run_acceptance_gate(
                db,
                ctx=ctx,
                user_id=current_user.id,
                project_id=project_id,
                iteration_id=iteration.id,
                version=version,
                base_version=base_version,
                requirement=note or "手动编辑源码",
                revision_note=note or None,
                preview_url=preview_url,
                confirm=data.confirm_acceptance,
                contract=desired_contract,
                manual_edit=True,
            )
            if gate_outcome.blocked:
                await _commit(db)
                raise acceptance.gate_error(gate_outcome)

        project.current_version = next_no
        project.preview_ready = True
        await _commit(db)

        if not acceptance.enabled():
            preview_url, preview_details = await _try_run_preview(
                db, html, version.id, current_user.id
            )
        version_tag = version.tag
        response = BuildResponse(
            project=await _summary(db, project),
            version=VersionSummary(
                id=version.id,
                internal_version_no=version.internal_version_no,
                label=version.label,
                created_at=version.created_at,
                acceptance_status=version.acceptance_status,
                tag=version.tag,
                change_kind=version.change_kind,
            ),
            message=_message_out(message),
            outline_title=current_title,
            artifact_html=html,
            preview_url=preview_url,
            iteration_id=iteration.id,
        )

    assert response is not None
    await _emit_delivery(
        ctx,
        html=response.artifact_html,
        preview_url=preview_url,
        preview_details=preview_details,
        version_tag=version_tag,
    )
    return response


@router.post("/projects/{project_id}/changes", response_model=BuildResponse)
async def change(
    project_id: int,
    data: ChangeRequest,
    build_id: Optional[str] = Query(default=None, max_length=64),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BuildResponse:
    """Phase 18：统一变更入口（主输入框 / 修改意见 / 手动编辑）。

    本批只统一入口与 Iteration 落库，不引入上下文分层、增量补丁与功能覆盖检查。
    """
    project = await _load_project(db, project_id, current_user.id)
    ctx = await _build_ctx(
        db, project_id=project_id, user_id=current_user.id, build_id=build_id
    )
    await _commit(db)
    run_id = _run_id(build_id)

    is_manual = data.html is not None
    # 只有生成路径会构造编排器；手动编辑没有 Agent 参与，Reviewer 质检按未启用处理。
    orchestrator: Optional[agent_orchestrator.AgentOrchestrator] = None
    base_version = None
    base_version_id = data.base_version_id
    if is_manual and base_version_id is None:
        if project.current_version:
            base_version = (
                await db.execute(
                    select(Studio_versions).where(
                        Studio_versions.project_id == project_id,
                        Studio_versions.user_id == current_user.id,
                        Studio_versions.internal_version_no == project.current_version,
                    )
                )
            ).scalar_one_or_none()
    elif base_version_id is not None:
        base_version = (
            await db.execute(
                select(Studio_versions).where(
                    Studio_versions.id == base_version_id,
                    Studio_versions.project_id == project_id,
                    Studio_versions.user_id == current_user.id,
                )
            )
        ).scalar_one_or_none()
        if base_version is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)

    generation_mode = "full"
    requested_mode: Optional[str] = None
    iteration_id = data.iteration_id
    if is_manual:
        if data.change_kind not in (None, "manual_edit") or data.generation_mode not in (
            None,
            "manual_edit",
        ):
            raise ValidationError(
                error_codes.INTERNAL_VALIDATION_FAILED,
                details={"reason": "手动编辑只能使用 manual_edit 模式"},
            )
        change_kind = "manual_edit"
    else:
        if data.outline is None:
            raise ValidationError(
                error_codes.INTERNAL_VALIDATION_FAILED,
                details={"reason": "outline 不能为空"},
            )
        if data.change_kind == "manual_edit" or data.generation_mode == "manual_edit":
            raise ValidationError(
                error_codes.INTERNAL_VALIDATION_FAILED,
                details={"reason": "manual_edit 模式必须提交 html"},
            )
        change_kind = _resolve_change_kind(
            data,
            base_version_id=base_version_id,
            revision_note=data.revision_note,
        )
        requested_mode = (
            data.generation_mode if data.generation_mode in GENERATION_MODES else None
        )
        generation_mode = requested_mode or "full"
        if iteration_id is None and studio_checkpoints.is_checkpoint_enabled():
            checkpoint_iteration = await _ensure_checkpoint_iteration(
                db,
                user_id=current_user.id,
                project_id=project_id,
                requirement=data.requirement,
                change_kind=change_kind,
                parent_version_id=base_version.id if base_version else None,
            )
            iteration_id = checkpoint_iteration.id if checkpoint_iteration else None

    parent_contract = artifact_contract.contract_from_version(base_version)
    contract_report: Dict[str, Any] = {}
    manual_patch_changes: List[Dict[str, Any]] = []
    if not is_manual and data.contract_patch is not None:
        raise ValidationError(
            error_codes.STUDIO_CONTRACT_PATCH_FORBIDDEN,
            details={"reason": "contract_patch_requires_manual_edit"},
        )
    if is_manual:
        if data.contract_patch is not None:
            # N2：显式契约 patch 以白名单变更覆盖继承契约。
            desired_contract, manual_patch_changes = _apply_manual_contract_patch(
                data, base_version
            )
        else:
            # 兼容既有手动编辑：需求文本仍可触发契约变更；继承断言失败按 N2 降级。
            desired_contract = artifact_contract.build_contract(
                data.requirement,
                revision_note=data.revision_note or data.note or data.requirement,
                base_version_id=base_version.id if base_version else None,
                parent=parent_contract,
            )
    else:
        assert data.outline is not None
        outline_dict = data.outline.model_dump()
        desired_contract = artifact_contract.contract_from_payload(data.contract)
        if desired_contract is None:
            built_contract = artifact_contract.build_contract(
                data.requirement,
                revision_note=data.revision_note or "",
                base_version_id=base_version.id if base_version else None,
                parent=parent_contract,
            )
            desired_contract = (
                built_contract
                if built_contract.app.type != "generic" or built_contract.initial_state
                else (
                    artifact_contract.contract_from_outline(outline_dict)
                    or built_contract
                )
            )
        try:
            artifact_contract.validate_final_contract(desired_contract)
            allow_core_update = False
            if parent_contract is not None:
                for entry in desired_contract.initial_state:
                    before = parent_contract.state_entry(entry.key)
                    if before is not None and before.value != entry.value and entry.source == "user_explicit":
                        allow_core_update = True
                        break
            reconciled, _, contract_report = artifact_contract.reconcile_outline_contract(
                outline_dict,
                desired_contract,
                allow_core_update=allow_core_update,
            )
            data.outline = data.outline.model_copy(update={"contract": reconciled["contract"]})
        except (
            artifact_contract.ContractConflictError,
            artifact_contract.ContractValidationError,
            artifact_contract.ContractIncompleteError,
        ) as exc:
            raise _contract_error(exc) from exc
        contract_for_revision = (
            artifact_contract.contract_from_payload(data.outline.contract)
            or desired_contract
        )
    if is_manual:
        #: 手动编辑的契约就是最终契约（不做 outline 调停）。
        contract_for_revision = desired_contract
        if data.contract_patch is not None:
            manual_revision_changes: Optional[List[Dict[str, Any]]] = manual_patch_changes
        elif parent_contract is not None:
            #: 需求文本触发的手动契约变更：按前后契约差异记录。
            manual_revision_changes = None
        else:
            #: 无父契约时契约仅用于断言推导、不落库，不写虚假的“全量新增”。
            manual_revision_changes = []

    preview_url: Optional[str] = None
    preview_details: Dict[str, Any] = {}
    version_tag: Optional[str] = None
    response: Optional[BuildResponse] = None
    context_manifest: Optional[Dict[str, Any]] = None
    fallback_reason: Optional[str] = None
    feature_snapshot: Optional[Dict[str, Any]] = None
    feature_coverage: Optional[Dict[str, Any]] = None
    pending_confirmation: Optional[Dict[str, Any]] = None

    async with _BuildStage(
        ctx,
        "artifact",
        "开始处理变更",
        "变更已保存",
        usage_ctx=_usage_ctx(
            db,
            user_id=current_user.id,
            build_id=build_id,
            project_id=project_id,
            iteration_id=iteration_id,
        ),
        requirement=data.requirement,
    ):
        model = "manual-edit"
        manual_security: Optional[Dict[str, Any]] = None
        if is_manual:
            try:
                artifact_html = validate_artifact_html(data.html or "")
            except ValueError as exc:
                raise ValidationError(
                    error_codes.ARTIFACT_INVALID, details={"reason": str(exc)}
                ) from exc
            # N2：手动编辑先安全扫描（默认 warn 只记录；block 开关命中三类才拒绝）。
            manual_security = _manual_edit_security(artifact_html)
            # 手动编辑不改 Outline：沿用父版本功能契约，不触发移除检查。
            feature_snapshot = (
                feature_contract.snapshot_from_version(base_version) if base_version else None
            )
        else:
            assert data.outline is not None
            async with user_ai_config.activate_user_provider(
                db, current_user.id, _config_id(data.profile)
            ) as provider:
                orchestrator = _agent_runner(
                    db,
                    user_id=current_user.id,
                    project_id=project_id,
                    run_id=run_id,
                    provider=studio_ai.get_provider(),
                    iteration_id=iteration_id,
                )
                if orchestrator.handoffs is not None:
                    await orchestrator.handoffs.approve_pending()
                try:
                    generated = await _generate_artifact(
                        orchestrator,
                        project_name=project.name,
                        requirement=data.requirement,
                        plan_summary=data.plan_summary,
                        outline=data.outline.model_dump(),
                        profile=data.profile,
                        base_version=base_version,
                        change_kind=change_kind,
                        requested_mode=requested_mode,
                        revision_note=data.revision_note,
                        contract=desired_contract,
                    )
                except AppError:
                    raise
                except AllProvidersFailedError as exc:
                    _log_stage_failure(
                        "artifact",
                        exc,
                        user_id=current_user.id,
                        project_id=project_id,
                        build_id=build_id,
                        extra=_providers_summary(exc),
                    )
                    raise ProviderError(
                        error_codes.STUDIO_ARTIFACT_FAILED, details=_provider_details(exc)
                    ) from exc
                except Exception as exc:  # noqa: BLE001
                    _log_stage_failure(
                        "artifact",
                        exc,
                        user_id=current_user.id,
                        project_id=project_id,
                        build_id=build_id,
                    )
                    raise ProviderError(error_codes.STUDIO_ARTIFACT_FAILED) from exc
                artifact_html = generated["html"]
                generation_mode = generated["generation_mode"]
                fallback_reason = generated["fallback_reason"]
                context_manifest = dict(generated["context_manifest"] or {})
                context_manifest["contract"] = artifact_contract.contract_manifest(desired_contract)
                if contract_report.get("overridden"):
                    context_manifest["contract"]["overridden_keys"] = contract_report["overridden"]
                pending_confirmation = generated["pending_confirmation"]
                model = provider.model if provider is not None else "mock-fixed-v1"
                if generated["pending_confirmation"] is None:
                    # 没有产物时不做功能覆盖检查，避免为必然不发布的变更多花一次模型调用。
                    feature_snapshot, feature_coverage = await _check_feature_contract(
                        orchestrator,
                        requirement=data.requirement,
                        revision_note=data.revision_note,
                        outline=data.outline.model_dump(),
                        base_version=base_version,
                        contract=desired_contract,
                    )

            # 未解释的旧功能移除必须由用户确认后才能发布，不能只追加警告。
            if pending_confirmation is not None or feature_contract.requires_confirmation(
                feature_coverage, user_confirmed=data.confirm_feature_removal
            ):
                pending = pending_confirmation or {
                    "type": "feature_removal",
                    "removed": [
                        str(item.get("label") or "")
                        for item in (feature_coverage or {}).get("unexplained_removals") or []
                    ],
                }
                iteration_id = await _persist_pending_iteration(
                    db,
                    user_id=current_user.id,
                    project_id=project_id,
                    iteration_id=iteration_id,
                    change_kind=change_kind,
                    generation_mode=generation_mode,
                    requirement=data.requirement,
                    revision_note=data.revision_note,
                    plan_summary=data.plan_summary
                    or (base_version.plan_summary if base_version else ""),
                    outline=data.outline.model_dump(),
                    parent_version_id=base_version.id if base_version else None,
                    feature_snapshot=feature_snapshot,
                    feature_coverage=feature_coverage,
                    manifest=_mark_generation(
                        context_manifest or {},
                        generation_mode,
                        fallback_reason,
                        previous=(await _previous_iteration_manifest(
                            db, iteration_id=iteration_id, user_id=current_user.id, project_id=project_id
                        )),
                        outline_mode=data.outline_mode,
                    ),
                    pending=pending,
                )
                raise _needs_confirmation(pending, iteration_id=iteration_id)
            if data.confirm_feature_removal and feature_coverage is not None:
                if feature_coverage.get("action") not in ("pass", "confirmed"):
                    feature_contract.mark_user_confirmed(feature_coverage)

            try:
                artifact_html = validate_artifact_html(artifact_html)
            except ValueError as exc:
                if orchestrator is not None:
                    await orchestrator.mark_failed(
                        "artifact", error_code=error_codes.STUDIO_ARTIFACT_INVALID
                    )
                raise ProviderError(
                    error_codes.STUDIO_ARTIFACT_INVALID, details={"reason": str(exc)}
                ) from exc

        await _emit_review(ctx, orchestrator, artifact_html, source="change")
        project = await _load_project(db, project_id, current_user.id)
        latest_no = await db.scalar(
            select(func.max(Studio_versions.internal_version_no)).where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
            )
        )
        next_no = int(latest_no or 0) + 1

        if is_manual:
            current_title = "手动编辑"
            if base_version and base_version.label:
                tail = base_version.label.split("·", 1)[-1].strip() if "·" in base_version.label else base_version.label
                tail = tail.split("（")[0].strip()
                current_title = tail or current_title
            note = data.note.strip()
            label = current_title
            if note:
                label += f" · {note}"
            requirement = note or "手动编辑源码"
            revision_note = note or None
            plan_summary = base_version.plan_summary if base_version else ""
            # 手动编辑不改结构，但必须把父版本/请求里的契约快照带到新版本，避免契约丢失。
            outline_payload = (
                loads_json(base_version.outline_json)
                if base_version is not None
                else (data.outline.model_dump() if data.outline is not None else None)
            )
        else:
            assert data.outline is not None
            current_title = data.outline.title or "原型"
            label = current_title
            if base_version:
                label += f"（迭代自 {_public_version_ref(base_version)}）"
            requirement = data.requirement
            revision_note = data.revision_note
            plan_summary = data.plan_summary or (base_version.plan_summary if base_version else "")
            outline_payload = data.outline.model_dump()

        if outline_payload is not None:
            outline_payload = dict(outline_payload)
            outline_payload["contract"] = desired_contract.to_payload()
        if is_manual and feature_snapshot is None and isinstance(outline_payload, dict):
            # 手动编辑不跑生成链路，但快照仍要落库：从父 Outline 与契约确定性产出。
            feature_snapshot = feature_contract.build_snapshot(
                outline_payload, desired_contract
            )

        iterations = StudioIterationsService(db)
        iteration_fields: Dict[str, Any] = {
            "change_kind": change_kind,
            "generation_mode": generation_mode,
            "requirement": requirement,
            "revision_note": revision_note,
            "plan": {"summary": plan_summary, "steps": []},
            "parent_version_id": base_version.id if base_version else None,
            "summary": label,
        }
        if outline_payload is not None:
            iteration_fields["outline"] = outline_payload
        if feature_snapshot is not None:
            iteration_fields["feature_snapshot"] = {
                "snapshot": feature_snapshot,
                "coverage": feature_coverage,
            }
        manifest = _mark_generation(
            context_manifest,
            generation_mode,
            fallback_reason,
            previous=await _previous_iteration_manifest(
                db, iteration_id=iteration_id, user_id=current_user.id, project_id=project_id
            ),
            outline_mode=data.outline_mode,
        )
        if feature_coverage is not None:
            manifest["feature_contract"] = feature_coverage
        iteration_fields["context_manifest"] = manifest
        if iteration_id is not None:
            iteration = await iterations.update_iteration(
                iteration_id,
                user_id=current_user.id,
                project_id=project_id,
                **iteration_fields,
            )
            if iteration is None:
                raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
        else:
            iteration = await iterations.create_iteration(
                user_id=current_user.id,
                project_id=project_id,
                **iteration_fields,
            )
        version = Studio_versions(
            user_id=current_user.id,
            project_id=project_id,
            internal_version_no=next_no,
            label=label,
            plan_summary=plan_summary,
            **version_fields(iteration),
        )
        # 2.0：正文写入 Git（commit + tag + 当前 ref），数据库只存快照元数据。
        snapshot_fields = _commit_artifact_to_git(
            current_user.id, project_id, artifact_html
        )
        for field, value in snapshot_fields.items():
            setattr(version, field, value)
        version.snapshot_state = "ready"
        version.feature_snapshot = dumps_json(feature_snapshot)
        if manual_security is not None:
            version.manual_edit_security_json = dumps_json(manual_security)
        db.add(version)
        await db.flush()
        await iterations.set_result_version(
            iteration.id, version.id, user_id=current_user.id, project_id=project_id
        )
        await _record_contract_revision(
            db,
            user_id=current_user.id,
            project_id=project_id,
            version_id=version.id,
            iteration_id=iteration.id,
            source=(
                contract_revision.SOURCE_MANUAL_EDIT
                if is_manual
                else contract_revision.SOURCE_GENERATION
            ),
            actor=(
                contract_revision.ACTOR_USER
                if is_manual
                else contract_revision.ACTOR_GENERATOR
            ),
            parent=parent_contract,
            current=contract_for_revision,
            changes=manual_revision_changes if is_manual else None,
        )
        if orchestrator is not None:
            await orchestrator.attach_version(version.id)

        # 手动编辑没有模型调用；生成路径优先用真实思考，否则用 Outline 的功能描述。
        narrative = None
        if not is_manual:
            narrative = model_narrative.peek() or model_narrative.from_outline(
                data.outline.model_dump() if data.outline else None
            )
        message = await _append_message(
            db,
            project_id=project_id,
            user_id=current_user.id,
            role="assistant",
            kind="build",
            content=(
                f"已手动编辑产物并提交为草稿 {label}。"
                if is_manual
                else f"已生成「{current_title}」的可运行内容（草稿，存为版本后才有版本标识）。"
                + feature_contract.warning_text(feature_coverage)
            ),
            meta={
                "version_id": version.id,
                "tag": version.tag,
                "title": current_title,
                "model": model,
                "base_version_id": base_version_id,
                "iteration_id": iteration.id,
                "change_kind": change_kind,
                "generation_mode": generation_mode,
                "revision_note": revision_note,
                "fallback_reason": fallback_reason,
                **({"narrative": narrative} if narrative else {}),
            },
        )

        async def regenerate(evidence_requirement: str) -> Optional[str]:
            """失败证据重试：手动编辑没有 AI 产物可重生成，直接返回 None。"""
            if is_manual or data.outline is None:
                return None
            async with user_ai_config.activate_user_provider(
                db, current_user.id, _config_id(data.profile)
            ):
                retry_orchestrator = _agent_runner(
                    db,
                    user_id=current_user.id,
                    project_id=project_id,
                    run_id=run_id,
                    provider=studio_ai.get_provider(),
                    iteration_id=iteration.id,
                )
                if retry_orchestrator.handoffs is not None:
                    await retry_orchestrator.handoffs.approve_pending()
                regenerated = await _generate_artifact(
                    retry_orchestrator,
                    project_name=project.name,
                    requirement=evidence_requirement,
                    plan_summary=data.plan_summary,
                    outline=data.outline.model_dump(),
                    profile=data.profile,
                    base_version=base_version,
                    change_kind=change_kind,
                    requested_mode=requested_mode,
                    revision_note=data.revision_note,
                    contract=desired_contract,
                )
            if regenerated["pending_confirmation"] is not None:
                return None
            return regenerated["html"]

        async def complete_assertions():
            """确定性规则为空时，用当前 provider 补全断言（受控 provider 可离线）。"""
            if is_manual or data.outline is None:
                return []
            async with user_ai_config.activate_user_provider(
                db, current_user.id, _config_id(data.profile)
            ):
                return await studio_ai.get_provider().assertions(
                    requirement,
                    revision_note=revision_note or "",
                    parent_features=_parent_contract_labels(base_version),
                    outline=data.outline.model_dump(),
                    profile=data.profile,
                )

        async def repair_patch(plan: acceptance_repair.RepairPlan) -> Any:
            """Phase 20：只把失败证据与目标块送给 provider，不注入整页 HTML。"""
            if is_manual or data.outline is None:
                return {}
            async with user_ai_config.activate_user_provider(
                db, current_user.id, _config_id(data.profile)
            ):
                return await studio_ai.get_provider().repair_patch(
                    requirement,
                    target=plan.target,
                    failed=plan.failed_evidence,
                    parent_block=plan.parent_block,
                    allowed_scope=plan.allowed_scope,
                    plan_reason=plan.reason,
                    selectors=plan.selectors,
                    section_key=plan.section_key or "",
                    block_index=plan.block_index,
                    block_id=plan.block_id or "",
                    revision_note=revision_note or "",
                    profile=data.profile,
                )

        if acceptance.enabled():
            preview_url, preview_details = await _try_run_preview(
                db, artifact_html, version.id, current_user.id
            )
            gate_outcome = await _run_acceptance_gate(
                db,
                ctx=ctx,
                user_id=current_user.id,
                project_id=project_id,
                iteration_id=iteration.id,
                version=version,
                base_version=base_version,
                requirement=requirement,
                revision_note=revision_note,
                preview_url=preview_url,
                confirm=data.confirm_acceptance,
                outline=data.outline.model_dump() if data.outline else None,
                contract=desired_contract,
                remove_assertion_ids=data.remove_assertion_ids,
                confirm_assertion_removal=data.confirm_assertion_removal,
                assertion_completer=complete_assertions,
                manual_edit=is_manual,
            )
            # 手动编辑不自动改用户源码；生成路径才尝试定向修复。
            if not is_manual:
                gate_outcome = await _repair_acceptance_with_directed_patches(
                    db,
                    ctx=ctx,
                    user_id=current_user.id,
                    project_id=project_id,
                    iteration_id=iteration.id,
                    version=version,
                    base_version=base_version,
                    requirement=requirement,
                    revision_note=revision_note,
                    outline=data.outline.model_dump() if data.outline else None,
                    outcome=gate_outcome,
                    patch_generator=repair_patch,
                    remove_assertion_ids=data.remove_assertion_ids,
                    confirm_assertion_removal=data.confirm_assertion_removal,
                    assertion_completer=complete_assertions,
                    contract=desired_contract,
                )
            gate_outcome = await _retry_acceptance_with_evidence(
                db,
                ctx=ctx,
                user_id=current_user.id,
                project_id=project_id,
                iteration_id=iteration.id,
                version=version,
                base_version=base_version,
                requirement=requirement,
                revision_note=revision_note,
                outline=data.outline.model_dump() if data.outline else None,
                outcome=gate_outcome,
                regenerate=regenerate,
                remove_assertion_ids=data.remove_assertion_ids,
                confirm_assertion_removal=data.confirm_assertion_removal,
                assertion_completer=complete_assertions,
                contract=desired_contract,
            )
            context_manifest = _attach_contract_audit(
                context_manifest, desired_contract, gate_outcome
            )
            if gate_outcome.blocked:
                await _commit(db)
                raise acceptance.gate_error(gate_outcome)
            artifact_html = _version_html(version) or artifact_html

        project.current_version = next_no
        project.preview_ready = True

        if not is_manual:
            plans = (
                await db.execute(
                    select(Studio_messages)
                    .where(
                        Studio_messages.project_id == project_id,
                        Studio_messages.user_id == current_user.id,
                        Studio_messages.kind == "plan",
                    )
                    .order_by(Studio_messages.id.desc())
                )
            ).scalars().all()
            plan_message = next(
                (
                    row
                    for row in plans
                    if _parse_meta(row.meta).get("requirement") == data.requirement
                    and _plan_request_text(_parse_meta(row.meta).get("plan", {})) == data.plan_summary
                ),
                None,
            )
            if plan_message:
                meta = _parse_meta(plan_message.meta)
                meta.update(approved=True, version_id=version.id)
                plan_message.meta = json.dumps(meta, ensure_ascii=False)

        await _commit(db)

        if not acceptance.enabled():
            preview_url, preview_details = await _try_run_preview(
                db, artifact_html, version.id, current_user.id
            )
        version_tag = version.tag
        response = BuildResponse(
            project=await _summary(db, project),
            version=VersionSummary(
                id=version.id,
                internal_version_no=version.internal_version_no,
                label=version.label,
                created_at=version.created_at,
                acceptance_status=version.acceptance_status,
                tag=version.tag,
                change_kind=version.change_kind,
            ),
            message=_message_out(message),
            outline_title=current_title,
            artifact_html=artifact_html,
            preview_url=preview_url,
            iteration_id=iteration.id,
            generation_mode=generation_mode,
            fallback_reason=fallback_reason,
        )

    assert response is not None
    await _emit_delivery(
        ctx,
        html=response.artifact_html,
        preview_url=preview_url,
        preview_details=preview_details,
        version_tag=version_tag,
    )
    return response


@router.post(
    "/projects/{project_id}/builds",
    response_model=BuildStartResponse,
    status_code=201,
)
async def start_build(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BuildStartResponse:
    """为一次完整的 plan→outline→artifact 构建创建终端会话。"""
    await _load_project(db, project_id, current_user.id)
    build_id = uuid.uuid4().hex
    await build_log.append_event(
        db,
        user_id=current_user.id,
        project_id=project_id,
        build_id=build_id,
        type=build_log.LOG,
        message="构建终端已就绪，等待阶段开始。",
        data={},
    )
    await _commit(db)
    try:
        await build_log.prune_events(
            db, user_id=current_user.id, project_id=project_id
        )
        await _commit(db)
    except Exception:  # noqa: BLE001 - 保留策略失败不影响构建
        logger.warning("清理历史构建事件失败：project=%s", project_id, exc_info=True)
        await db.rollback()
    return BuildStartResponse(build_id=build_id)


@router.get(
    "/projects/{project_id}/builds/latest",
    response_model=BuildEventsResponse,
)
async def latest_build(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> BuildEventsResponse:
    """刷新页面后回看最近一次构建的事件（按 user_id 过滤）。"""
    await _load_project(db, project_id, current_user.id)
    build_id = await build_log.latest_build_id(
        db, user_id=current_user.id, project_id=project_id
    )
    if not build_id:
        return BuildEventsResponse()
    rows = await build_log.list_events(
        db, user_id=current_user.id, project_id=project_id, build_id=build_id
    )
    return BuildEventsResponse(
        build_id=build_id,
        events=[BuildEventOut(**build_log.serialize_event(row)) for row in rows],
    )


@router.get("/projects/{project_id}/builds/{build_id}/stream")
async def stream_build(
    project_id: int,
    build_id: str,
    current_user: UserResponse = Depends(get_stream_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """SSE 事件流：先回放历史事件，再轮询新增事件；遇到 done/error 主动关闭。

    鉴权沿用 Phase 17 的 JWT：优先 Authorization: Bearer，浏览器原生 EventSource
    可用 ?access_token= 查询参数兜底（两者校验逻辑完全一致）。
    """
    await _load_project(db, project_id, current_user.id)
    await _require_build(
        db, project_id=project_id, user_id=current_user.id, build_id=build_id
    )
    user_id = current_user.id
    session_factory = _stream_session_factory(db)

    async def event_stream() -> AsyncIterator[str]:
        last_seq = 0
        started_at = time.monotonic()
        last_beat = started_at
        while True:
            async with session_factory() as session:
                rows = await build_log.list_events(
                    session,
                    user_id=user_id,
                    project_id=project_id,
                    build_id=build_id,
                    after_seq=last_seq,
                )
            for row in rows:
                last_seq = max(last_seq, row.seq)
                yield build_log.sse_frame(row)
                if row.type in build_log.TERMINAL_TYPES:
                    return
            now = time.monotonic()
            if now - started_at >= SSE_MAX_SECONDS:
                return
            if now - last_beat >= SSE_HEARTBEAT_SECONDS:
                last_beat = now
                yield ": keep-alive\n\n"
            await asyncio.sleep(SSE_POLL_SECONDS)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post(
    "/projects/{project_id}/versions/backfill",
    response_model=VersionBackfillResponse,
)
async def backfill_versions(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VersionBackfillResponse:
    """为历史版本补建 Iteration 与扩展字段；只处理缺失 iteration_id 的版本。"""
    project = await _load_project(db, project_id, current_user.id)
    result = await StudioBackfillService(db).backfill_project(
        user_id=current_user.id,
        project_id=project.id,
    )
    await db.commit()
    return VersionBackfillResponse(project_id=project.id, **result)


@router.get("/versions/{version_id}", response_model=VersionDetail)
async def get_version(
    version_id: int,
    project_id: Optional[int] = Query(default=None, description="可选的所属项目，用于双重隔离校验"),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VersionDetail:
    version = await _load_version(db, version_id, current_user.id)
    if project_id is not None and version.project_id != project_id:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    iteration = None
    if version.iteration_id is not None:
        iteration = await StudioIterationsService(db).get_iteration(
            version.iteration_id,
            user_id=current_user.id,
            project_id=version.project_id,
        )
    previous = await _load_previous_version(db, version, current_user.id)
    detail = version_detail.build_version_detail(version, iteration, previous)
    detail["on_mainline"] = _on_mainline(
        _snapshot_for(current_user.id, version.project_id), version
    )
    detail["manual_edit_security"] = loads_json(version.manual_edit_security_json)
    return VersionDetail(**detail)


@router.post("/versions/{version_id}/save", response_model=VersionSummary)
async def save_version(
    version_id: int,
    project_id: Optional[int] = Query(default=None, description="可选的所属项目，用于双重隔离校验"),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VersionSummary:
    """显式“存为版本”：先把版本号按确认序分配，再把该提交打成不可变 tag。

    版本号按“第几次确认”递增（v1、v2…），与草稿行号无关；只有本入口创建版本
    tag。已存在的 tag 不移动（指向别的提交时拒绝），重复调用幂等复用已有版本号。
    """
    version = await _load_version(db, version_id, current_user.id)
    if project_id is not None and version.project_id != project_id:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    snapshot = _snapshot_for(current_user.id, version.project_id)
    snapshot.init_repo()
    next_no = version.confirmed_no or await _next_confirmed_no(
        db, current_user.id, version.project_id
    )
    saved = version_store.save_version(snapshot, version, int(next_no))
    version.tag = saved["tag"]
    version.confirmed_no = saved["confirmed_no"]
    version.commit_sha = saved["commit_sha"]
    version.snapshot_state = "ready"
    project = await _load_project(db, version.project_id, current_user.id)
    project.current_version = version.internal_version_no
    project.preview_ready = True
    await _commit(db)
    return VersionSummary(
        id=version.id,
        internal_version_no=version.internal_version_no,
        label=version.label,
        created_at=version.created_at,
        acceptance_status=version.acceptance_status,
        tag=version.tag,
        change_kind=version.change_kind,
        on_mainline=True,
    )


@router.get("/projects/{project_id}/drafts", response_model=DraftListResponse)
async def list_project_drafts(
    project_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DraftListResponse:
    """草稿层列表：草稿分支上的提交（新→旧），逐条标出是否在当前主线上。"""
    await _load_project(db, project_id, current_user.id)
    snapshot = _snapshot_for(current_user.id, project_id)
    current_sha = snapshot.current_ref_sha()
    return DraftListResponse(
        project_id=project_id,
        drafts=[
            DraftCommitOut(
                sha=item["sha"],
                parent_sha=item["parent_sha"] or None,
                committed_at=item["committed_at"] or None,
                on_mainline=snapshot.is_ancestor(item["sha"], current_sha),
            )
            for item in snapshot.list_commits(limit=limit)
        ],
    )


@router.get(
    "/projects/{project_id}/versions",
    response_model=VersionListResponse,
)
async def list_project_versions(
    project_id: int,
    limit: int = Query(default=100, ge=1, le=200),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VersionListResponse:
    """版本卡列表：只列已显式“存为版本”的 tag（新→旧），草稿仍走 /drafts。"""
    await _load_project(db, project_id, current_user.id)
    rows = (
        await db.execute(
            select(Studio_versions)
            .where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
                Studio_versions.tag.is_not(None),
            )
            .order_by(Studio_versions.internal_version_no.desc())
            .limit(limit)
        )
    ).scalars().all()
    snapshot = _snapshot_for(current_user.id, project_id)
    current_sha = snapshot.current_ref_sha()
    return VersionListResponse(
        project_id=project_id,
        versions=[
            VersionSummary(
                id=row.id,
                internal_version_no=row.internal_version_no,
                label=row.label,
                created_at=row.created_at,
                acceptance_status=row.acceptance_status,
                tag=row.tag,
                change_kind=row.change_kind,
                on_mainline=_on_mainline(snapshot, row, current_sha),
            )
            for row in rows
        ],
    )


@router.post(
    "/projects/{project_id}/workspace/reconcile",
    response_model=WorkspaceReconcileOut,
)
async def reconcile_project_workspace(
    project_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> WorkspaceReconcileOut:
    """手动触发项目对账（启动自检同一套检测）：只报告并登记审计，不修不改写。"""
    await _load_project(db, project_id, current_user.id)
    snapshot = _snapshot_for(current_user.id, project_id)
    if not (snapshot.repo_dir / ".git").exists():
        raise AppError(error_codes.ARTIFACT_SNAPSHOT_MISSING, details={"project_id": project_id})
    versions = (
        await db.execute(
            select(Studio_versions).where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
            )
        )
    ).scalars().all()
    result = await workspace_selfcheck.reconcile_project(
        db,
        snapshot=snapshot,
        versions=versions,
        user_id=current_user.id,
        project_id=project_id,
    )
    await _commit(db)
    return WorkspaceReconcileOut(project_id=project_id, **result)


@router.get(
    "/projects/{project_id}/versions/{version_id}/acceptance",
    response_model=AcceptanceReportListOut,
)
async def list_version_acceptance_reports(
    project_id: int,
    version_id: int,
    limit: int = Query(default=20, ge=1, le=100),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AcceptanceReportListOut:
    """查询版本的验收报告（含重试轮次与删除断言审计）；不含 HTML 与截图。"""
    await _load_project(db, project_id, current_user.id)
    version = await db.scalar(
        select(Studio_versions).where(
            Studio_versions.id == version_id,
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == current_user.id,
        )
    )
    if version is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    rows = (
        await db.execute(
            select(AcceptanceReport)
            .where(
                AcceptanceReport.user_id == current_user.id,
                AcceptanceReport.project_id == project_id,
                AcceptanceReport.version_id == version_id,
            )
            .order_by(AcceptanceReport.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    repair_rows = (
        await db.execute(
            select(AcceptanceRepair)
            .where(
                AcceptanceRepair.user_id == current_user.id,
                AcceptanceRepair.project_id == project_id,
                AcceptanceRepair.version_id == version_id,
            )
            .order_by(AcceptanceRepair.round.asc(), AcceptanceRepair.id.asc())
            .limit(limit)
        )
    ).scalars().all()
    return AcceptanceReportListOut(
        reports=[_acceptance_report_out(row) for row in rows],
        repairs=[_acceptance_repair_out(row) for row in repair_rows],
    )


@router.post(
    "/projects/{project_id}/versions/{version_id}/acceptance/decision",
    response_model=AcceptanceDecisionOut,
)
async def decide_acceptance_failure(
    project_id: int,
    version_id: int,
    data: AcceptanceDecisionRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AcceptanceDecisionOut:
    """验收失败终态：保留原版本 / 手动修复 / 带风险发布（必须显式确认并写审计）。

    只有 ``acceptance_status=failed`` 的草稿可以走本入口；``unverified`` /
    ``not_applicable`` 仍走重新提交时的 ``confirm_acceptance``。
    """
    project = await _load_project(db, project_id, current_user.id)
    version = await db.scalar(
        select(Studio_versions).where(
            Studio_versions.id == version_id,
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == current_user.id,
        )
    )
    if version is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    if version.acceptance_status != acceptance.STATUS_FAILED:
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": "acceptance_decision_not_allowed", "status": version.acceptance_status},
        )

    latest = await db.scalar(
        select(AcceptanceReport)
        .where(
            AcceptanceReport.user_id == current_user.id,
            AcceptanceReport.project_id == project_id,
            AcceptanceReport.version_id == version_id,
        )
        .order_by(AcceptanceReport.id.desc())
        .limit(1)
    )
    report_id = data.report_id if data.report_id is not None else (latest.id if latest else None)
    if data.report_id is not None:
        owned = await db.scalar(
            select(AcceptanceReport).where(
                AcceptanceReport.id == data.report_id,
                AcceptanceReport.user_id == current_user.id,
                AcceptanceReport.project_id == project_id,
                AcceptanceReport.version_id == version_id,
            )
        )
        if owned is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
        latest = owned
    # N1：报告必须绑定当前版本的内容指纹；对不上说明报告看的是别的产物，拒绝推进。
    if latest is not None and (latest.content_sha256 or None) != (version.content_sha256 or None):
        raise ConflictError(
            error_codes.STUDIO_ACCEPTANCE_REPORT_MISMATCH,
            details={
                "report_id": latest.id,
                "acceptance_status": version.acceptance_status,
            },
        )

    if data.action == "risk_publish":
        if not data.confirm:
            raise ValidationError(
                error_codes.INTERNAL_VALIDATION_FAILED,
                details={"reason": "risk_publish_requires_confirmation"},
            )
        project.current_version = version.internal_version_no
        project.preview_ready = True

    decision = AcceptanceDecision(
        user_id=current_user.id,
        project_id=project_id,
        version_id=version_id,
        report_id=report_id,
        action=data.action,
        reason=data.reason,
    )
    db.add(decision)
    await db.flush()
    await _commit(db)
    return AcceptanceDecisionOut(
        id=decision.id,
        action=decision.action,
        version_id=version.id,
        version_tag=version.tag,
        project_current_version_tag=await _current_version_tag(db, project),
        created_at=decision.created_at,
    )


def _acceptance_report_out(row: AcceptanceReport) -> AcceptanceReportOut:
    return AcceptanceReportOut(
        id=row.id,
        project_id=row.project_id,
        version_id=row.version_id,
        iteration_id=row.iteration_id,
        status=row.status,
        content_sha256=row.content_sha256,
        attempt=row.attempt,
        retry_of_report_id=row.retry_of_report_id,
        assertions=_json_list(row.assertions_json),
        results=_json_list(row.results_json),
        deleted_assertions=_json_list(row.deleted_assertions_json),
        runner=row.runner,
        duration_ms=row.duration_ms,
        created_at=row.created_at,
    )


def _acceptance_repair_out(row: AcceptanceRepair) -> AcceptanceRepairOut:
    plan = loads_json(row.plan_json)
    return AcceptanceRepairOut(
        id=row.id,
        project_id=row.project_id,
        version_id=row.version_id,
        iteration_id=row.iteration_id,
        base_report_id=row.base_report_id,
        round=row.round,
        target=row.target,
        status=row.status,
        plan=plan if isinstance(plan, dict) else {},
        result_report_id=row.result_report_id,
        reason=row.reason,
        created_at=row.created_at,
    )


def _json_list(raw: Optional[str]) -> List[Dict[str, Any]]:
    payload = loads_json(raw)
    if not isinstance(payload, list):
        return []
    return [item for item in payload if isinstance(item, dict)]


@router.post("/versions/{version_id}/run", response_model=ExecutionResponse)
async def run_version(
    version_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ExecutionResponse:
    """对已保存版本重新启动沙箱预览。"""
    version = await _load_version(db, version_id, current_user.id)

    service = ExecutionService(db)
    try:
        execution = await service.run_html(_version_html(version) or "", version_id, current_user.id)
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.error("启动版本预览失败：%s", type(exc).__name__)
        raise SandboxUnavailableError(
            error_codes.SANDBOX_START_FAILED, details={"reason": type(exc).__name__}
        ) from exc

    return ExecutionResponse(
        id=execution.id,
        version_id=execution.version_id,
        status=execution.status,
        preview_url=execution.preview_url,
        started_at=execution.started_at,
        expires_at=execution.expires_at,
    )


@router.delete("/executions/{execution_id}", response_model=ExecutionResponse)
async def stop_execution(
    execution_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ExecutionResponse:
    """停止并清理一个沙箱执行。"""
    service = ExecutionService(db)
    execution = await service.stop(execution_id, user_id=current_user.id)
    if execution is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return ExecutionResponse(
        id=execution.id,
        version_id=execution.version_id,
        status=execution.status,
        preview_url=execution.preview_url,
        started_at=execution.started_at,
        expires_at=execution.expires_at,
    )


@router.post("/projects/{project_id}/restore", response_model=ProjectSummary)
async def restore_version(
    project_id: int,
    data: RestoreRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ProjectSummary:
    """恢复历史版本：草稿分支切到目标提交并移动指针，记录恢复前指针（可撤销）。

    不新增版本卡、不改写任何 tag；被切走的提交挂在保留 ref 下成为旁支。
    """
    project = await _load_project(db, project_id, current_user.id)
    result = await db.execute(
        select(Studio_versions).where(
            Studio_versions.id == data.version_id,
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == current_user.id,
        )
    )
    version = result.scalar_one_or_none()
    if version is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)

    if project.current_version == version.internal_version_no:
        return await _summary(db, project)

    target_ref = version.commit_sha or version.tag
    if not target_ref:
        raise AppError(error_codes.ARTIFACT_SNAPSHOT_MISSING, details={"version_id": version.id})

    snapshot = _snapshot_for(current_user.id, project_id)
    snapshot.init_repo()
    previous_sha = snapshot.current_ref_sha()
    # 恢复前的指针指向哪个版本：用于审计与“再恢复回去”，对外只写 tag。
    from_version = await db.scalar(
        select(Studio_versions)
        .where(
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == current_user.id,
            Studio_versions.internal_version_no == project.current_version,
        )
        .order_by(Studio_versions.id.desc())
        .limit(1)
    )
    restored_sha = snapshot.restore_to(target_ref)
    # 只报告历史读取不到的情况；恢复本身是切提交，旧提交仍在历史与旁支 ref 里。
    workspace_reconcile.record_repair(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action=workspace_reconcile.ACTION_RESTORE,
        version_id=version.id,
        details=json.dumps(
            {
                "from_version_id": from_version.id if from_version is not None else None,
                "from_version_tag": getattr(from_version, "tag", None),
                "from_commit_sha": previous_sha,
                "to_version_id": version.id,
                "to_version_tag": version.tag,
                "to_commit_sha": target_ref,
                "restored_commit_sha": restored_sha,
            },
            ensure_ascii=False,
        ),
    )
    project.current_version = version.internal_version_no
    project.preview_ready = True
    await _append_message(
        db,
        project_id=project_id,
        user_id=current_user.id,
        role="system",
        kind="note",
        content=f"已回滚到 {version.tag or '草稿'}。",
        meta={"version_id": version.id, "tag": version.tag},
    )
    await _commit(db)
    return await _summary(db, project)


@router.post(
    "/projects/{project_id}/versions/{version_id}/acceptance/confirm",
    response_model=AcceptanceDecisionOut,
)
async def confirm_unverified_version(
    project_id: int,
    version_id: int,
    data: UnverifiedConfirmRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> AcceptanceDecisionOut:
    """手动编辑继承断言失败后的显式确认：确认一次即推进当前指针并写审计。

    只允许 ``acceptance_status=unverified`` 的手动编辑草稿；报告内容指纹
    必须与版本内容一致，否则拒绝推进（``STUDIO_ACCEPTANCE_REPORT_MISMATCH``）。
    """
    project = await _load_project(db, project_id, current_user.id)
    version = await db.scalar(
        select(Studio_versions).where(
            Studio_versions.id == version_id,
            Studio_versions.project_id == project_id,
            Studio_versions.user_id == current_user.id,
        )
    )
    if version is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    if not data.confirm:
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": "unverified_confirm_required"},
        )
    if version.acceptance_status != acceptance.STATUS_UNVERIFIED:
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={
                "reason": "acceptance_confirm_not_allowed",
                "status": version.acceptance_status,
            },
        )
    if version.change_kind != "manual_edit":
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": "acceptance_confirm_manual_edit_only"},
        )
    latest = await db.scalar(
        select(AcceptanceReport)
        .where(
            AcceptanceReport.user_id == current_user.id,
            AcceptanceReport.project_id == project_id,
            AcceptanceReport.version_id == version_id,
            AcceptanceReport.status == acceptance.STATUS_UNVERIFIED,
        )
        .order_by(AcceptanceReport.id.desc())
        .limit(1)
    )
    if latest is None:
        raise ConflictError(
            error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE,
            message="没有可确认的未验证验收报告，请重新提交编辑。",
        )
    if loads_json(latest.deleted_assertions_json):
        raise ValidationError(
            error_codes.INTERNAL_VALIDATION_FAILED,
            details={"reason": "assertion_removal_requires_resubmit"},
        )
    if (latest.content_sha256 or None) != (version.content_sha256 or None):
        raise ConflictError(
            error_codes.STUDIO_ACCEPTANCE_REPORT_MISMATCH,
            details={"report_id": latest.id, "acceptance_status": version.acceptance_status},
        )
    snapshot = _snapshot_for(current_user.id, project_id)
    if version.commit_sha:
        snapshot.init_repo()
        snapshot.move_current_ref(version.commit_sha)
    project.current_version = version.internal_version_no
    project.preview_ready = True
    decision = AcceptanceDecision(
        user_id=current_user.id,
        project_id=project_id,
        version_id=version_id,
        report_id=latest.id,
        action="confirm_unverified",
        reason=data.reason,
    )
    db.add(decision)
    await db.flush()
    await _commit(db)
    return AcceptanceDecisionOut(
        id=decision.id,
        action=decision.action,
        version_id=version.id,
        version_tag=version.tag,
        project_current_version_tag=await _current_version_tag(db, project),
        created_at=decision.created_at,
    )


@router.post(
    "/projects/{project_id}/workspace/discard",
    response_model=DiscardEditOut,
)
async def discard_manual_edit(
    project_id: int,
    data: DiscardEditRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DiscardEditOut:
    """丢弃手动编辑：草稿分支回到进入编辑前的内容，不在主线留残留提交。

    丢弃是显式动作：被切走的提交仍挂在旁支保留 ref（不静默丢历史），但不再
    出现在草稿分支上；对应未确认草稿行标记 ``snapshot_state=discarded``。
    """
    project = await _load_project(db, project_id, current_user.id)
    base_version: Optional[Studio_versions] = None
    if data.base_version_id is not None:
        base_version = await db.scalar(
            select(Studio_versions).where(
                Studio_versions.id == data.base_version_id,
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
            )
        )
        if base_version is None:
            raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    elif data.commit_sha:
        base_version = await db.scalar(
            select(Studio_versions)
            .where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
                Studio_versions.commit_sha == data.commit_sha,
            )
            .order_by(Studio_versions.internal_version_no.desc())
            .limit(1)
        )
    elif project.current_version:
        base_version = await db.scalar(
            select(Studio_versions)
            .where(
                Studio_versions.project_id == project_id,
                Studio_versions.user_id == current_user.id,
                Studio_versions.internal_version_no == project.current_version,
            )
            .order_by(Studio_versions.id.desc())
            .limit(1)
        )

    target_ref = data.commit_sha or (
        (base_version.commit_sha or base_version.tag) if base_version is not None else None
    )
    if not target_ref:
        raise ValidationError(
            error_codes.STUDIO_DISCARD_BASE_REQUIRED,
            details={"reason": "no_base_commit"},
        )

    snapshot = _snapshot_for(current_user.id, project_id)
    snapshot.init_repo()
    previous_sha = snapshot.current_ref_sha()
    restored_sha = snapshot.restore_to(target_ref)

    # 只把本次编辑之后（基准行号之后）的未确认草稿标记为已丢弃；
    # 内容未变时复用的同一提交可能属于更早的版本行，不能误伤。
    if previous_sha and base_version is not None:
        rows = (
            await db.execute(
                select(Studio_versions).where(
                    Studio_versions.project_id == project_id,
                    Studio_versions.user_id == current_user.id,
                    Studio_versions.commit_sha == previous_sha,
                    Studio_versions.tag.is_(None),
                    Studio_versions.internal_version_no > base_version.internal_version_no,
                )
            )
        ).scalars().all()
        for row in rows:
            row.snapshot_state = "discarded"

    project.current_version = (
        base_version.internal_version_no if base_version is not None else None
    )
    workspace_reconcile.record_repair(
        db,
        user_id=current_user.id,
        project_id=project_id,
        action=workspace_reconcile.ACTION_DISCARD_EDIT,
        version_id=base_version.id if base_version is not None else None,
        details=json.dumps(
            {
                "base_version_id": base_version.id if base_version is not None else None,
                "base_version_tag": getattr(base_version, "tag", None),
                "discarded_commit_sha": previous_sha,
                "restored_commit_sha": restored_sha,
            },
            ensure_ascii=False,
        ),
    )
    await _commit(db)
    return DiscardEditOut(
        project_id=project_id,
        discarded_commit_sha=previous_sha,
        restored_commit_sha=restored_sha,
        current_version_tag=getattr(base_version, "tag", None),
        current_version=project.current_version,
    )


@router.get(
    "/versions/{version_id}/contract/revisions",
    response_model=ContractRevisionListOut,
)
async def list_contract_revisions(
    version_id: int,
    project_id: Optional[int] = Query(default=None, description="可选的所属项目，用于双重隔离校验"),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ContractRevisionListOut:
    """查询版本的契约变更审计（谁、何时、改了什么、来源）。"""
    version = await _load_version(db, version_id, current_user.id)
    if project_id is not None and version.project_id != project_id:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    rows = (
        await db.execute(
            select(StudioContractRevision)
            .where(
                StudioContractRevision.user_id == current_user.id,
                StudioContractRevision.project_id == version.project_id,
                StudioContractRevision.version_id == version_id,
            )
            .order_by(StudioContractRevision.id.asc())
        )
    ).scalars().all()
    revisions = [
        ContractRevisionOut(**contract_revision.revision_payload(row)) for row in rows
    ]
    return ContractRevisionListOut(version_id=version_id, revisions=revisions)


# ---------- Phase 12：队列执行器注册 ----------
def _task_user(user_id: str) -> UserResponse:
    """worker 内直接调用生成函数时使用的身份对象，仅用于 user_id 过滤。"""
    return UserResponse(id=user_id, email="", name=None, role="user")


async def _execute_plan_task(
    db: AsyncSession, *, user_id: str, project_id: int, payload: Dict[str, Any]
) -> Dict[str, Any]:
    result = await plan(
        project_id=project_id,
        data=PlanRequest(**payload),
        build_id=payload.get("build_id"),
        final=bool(payload.get("final")),
        current_user=_task_user(user_id),
        db=db,
    )
    return _plan_task_summary({}, result)


async def _execute_outline_task(
    db: AsyncSession, *, user_id: str, project_id: int, payload: Dict[str, Any]
) -> Dict[str, Any]:
    result = await outline(
        project_id=project_id,
        data=OutlineRequest(**payload),
        build_id=payload.get("build_id"),
        current_user=_task_user(user_id),
        db=db,
    )
    return _outline_task_summary({}, result)


async def _execute_artifact_task(
    db: AsyncSession, *, user_id: str, project_id: int, payload: Dict[str, Any]
) -> Dict[str, Any]:
    result = await artifact(
        project_id=project_id,
        data=ArtifactRequest(**payload),
        build_id=payload.get("build_id"),
        current_user=_task_user(user_id),
        db=db,
    )
    return _artifact_task_summary({}, result)


task_queue.register_executor("plan", _execute_plan_task)
task_queue.register_executor("outline", _execute_outline_task)
task_queue.register_executor("artifact", _execute_artifact_task)


# ---------- Phase 5：内部 checkpoint 查询与恢复 ----------
async def _load_checkpoint_iteration(
    db: AsyncSession, *, user_id: str, project_id: int, iteration_id: int
) -> StudioIteration:
    """checkpoint 关闭时统一 404；开启时按 user_id + project_id 校验归属。"""
    if not studio_checkpoints.is_checkpoint_enabled():
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    await _load_project(db, project_id, user_id)
    iteration = await StudioIterationsService(db).get_iteration(
        iteration_id, user_id=user_id, project_id=project_id
    )
    if iteration is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return iteration


def _checkpoint_store(
    db: AsyncSession, *, user_id: str, project_id: int, iteration_id: int
) -> studio_checkpoints.DbCheckpointStore:
    return studio_checkpoints.DbCheckpointStore(
        db, user_id=user_id, project_id=project_id, iteration_id=iteration_id
    )


async def _checkpoint_parent_version(
    db: AsyncSession, *, user_id: str, iteration: StudioIteration
) -> Optional[Studio_versions]:
    if iteration.parent_version_id is None:
        return None
    return (
        await db.execute(
            select(Studio_versions).where(
                Studio_versions.id == iteration.parent_version_id,
                Studio_versions.project_id == iteration.project_id,
                Studio_versions.user_id == user_id,
            )
        )
    ).scalar_one_or_none()


async def _save_resume_usage(
    db: AsyncSession, user_id: str, stage: str, token: Any
) -> None:
    """恢复路径与正常生成共用同一用量口径：每次 provider 调用落库一行。"""
    usage = ai_usage.finish_stage(token)
    if usage:
        await _persist_usage(
            {"db": db, "user_id": user_id, "build_id": None},
            stage,
            usage.get("entries") or [],
        )


async def _resume_plan(
    db: AsyncSession, *, user: UserResponse, project: Projects, iteration: StudioIteration
) -> None:
    parent = await _checkpoint_parent_version(db, user_id=user.id, iteration=iteration)
    tool_context = await _resume_tool_context(
        db, user_id=user.id, project_id=project.id, iteration_id=iteration.id
    )
    usage_token = ai_usage.begin_stage("plan")
    narrative_token = model_narrative.begin_stage("plan")
    narrative: Optional[Dict[str, Any]] = None
    try:
        async with user_ai_config.activate_user_provider(
            db, user.id, _config_id(None)
        ):
            orchestrator = _agent_runner(
                db,
                user_id=user.id,
                project_id=project.id,
                run_id=f"resume-{iteration.id}",
                provider=studio_ai.get_provider(),
                iteration_id=iteration.id,
                resume_aliases=tool_context["blocked_aliases"],
            )
            try:
                raw_plan = await orchestrator.plan(
                    iteration.requirement,
                    project_name=project.name,
                    change_inputs=_context_inputs(
                        project_name=project.name,
                        parent_html=_version_html(parent),
                        tool_results=tool_context["text"],
                    ),
                )
            except AppError:
                raise
            except AllProvidersFailedError as exc:
                raise ProviderError(
                    error_codes.STUDIO_PLAN_FAILED, details=_provider_details(exc)
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise ProviderError(error_codes.STUDIO_PLAN_FAILED) from exc
    finally:
        await _save_resume_usage(db, user.id, "plan", usage_token)
        narrative = model_narrative.finish_stage(narrative_token)
    try:
        payload = validate_plan_payload(raw_plan)
    except ValueError as exc:
        raise ProviderError(
            error_codes.STUDIO_PLAN_INVALID, details={"reason": str(exc)}
        ) from exc
    text = _plan_to_text(payload)
    await StudioIterationsService(db).update_iteration(
        iteration.id,
        user_id=user.id,
        project_id=project.id,
        plan=payload.model_dump(),
        summary=text,
        context_manifest=orchestrator.last_context_manifest,
    )
    latest_user = (
        await db.execute(
            select(Studio_messages)
            .where(
                Studio_messages.project_id == project.id,
                Studio_messages.user_id == user.id,
                Studio_messages.role == "user",
            )
            .order_by(Studio_messages.id.desc())
        )
    ).scalars().first()
    await _append_message(
        db,
        project_id=project.id,
        user_id=user.id,
        role="assistant",
        kind="plan",
        content=text,
        meta={
            "plan": payload.model_dump(),
            "requirement": iteration.requirement,
            "approved": False,
            "requirement_message_id": latest_user.id if latest_user else None,
            "iteration_id": iteration.id,
            "change_kind": iteration.change_kind,
            "resumed": True,
            **({"narrative": narrative} if narrative else {}),
        },
    )
    await _commit(db)


async def _resume_outline(
    db: AsyncSession, *, user: UserResponse, project: Projects, iteration: StudioIteration
) -> None:
    plan = iteration.plan_payload() or {}
    tool_context = await _resume_tool_context(
        db, user_id=user.id, project_id=project.id, iteration_id=iteration.id
    )
    usage_token = ai_usage.begin_stage("outline")
    try:
        async with user_ai_config.activate_user_provider(
            db, user.id, _config_id(None)
        ):
            orchestrator = _agent_runner(
                db,
                user_id=user.id,
                project_id=project.id,
                run_id=f"resume-{iteration.id}",
                provider=studio_ai.get_provider(),
                iteration_id=iteration.id,
                resume_aliases=tool_context["blocked_aliases"],
            )
            try:
                raw = await orchestrator.outline(
                    iteration.requirement,
                    plan,
                    change_inputs=_context_inputs(
                        project_name=project.name,
                        plan_summary=str(plan.get("summary") or ""),
                        tool_results=tool_context["text"],
                    ),
                )
            except AppError:
                raise
            except AllProvidersFailedError as exc:
                raise ProviderError(
                    error_codes.STUDIO_OUTLINE_FAILED, details=_provider_details(exc)
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise ProviderError(error_codes.STUDIO_OUTLINE_FAILED) from exc
    finally:
        await _save_resume_usage(db, user.id, "outline", usage_token)
    try:
        payload = validate_outline_payload(raw)
    except ValueError as exc:
        raise ProviderError(
            error_codes.STUDIO_OUTLINE_INVALID, details={"reason": str(exc)}
        ) from exc
    await StudioIterationsService(db).update_iteration(
        iteration.id,
        user_id=user.id,
        project_id=project.id,
        outline=payload.model_dump(),
        context_manifest=orchestrator.last_context_manifest,
    )
    await _commit(db)


async def _resume_artifact(
    db: AsyncSession, *, user: UserResponse, project: Projects, iteration: StudioIteration
) -> int:
    if iteration.result_version_id is not None:
        return iteration.result_version_id
    plan = iteration.plan_payload() or {}
    outline = iteration.outline_payload() or {}
    parent = await _checkpoint_parent_version(db, user_id=user.id, iteration=iteration)
    tool_context = await _resume_tool_context(
        db, user_id=user.id, project_id=project.id, iteration_id=iteration.id
    )
    usage_token = ai_usage.begin_stage("artifact")
    try:
        async with user_ai_config.activate_user_provider(
            db, user.id, _config_id(None)
        ):
            orchestrator = _agent_runner(
                db,
                user_id=user.id,
                project_id=project.id,
                run_id=f"resume-{iteration.id}",
                provider=studio_ai.get_provider(),
                iteration_id=iteration.id,
                resume_aliases=tool_context["blocked_aliases"],
            )
            try:
                generated = await _generate_artifact(
                    orchestrator,
                    project_name=project.name,
                    requirement=iteration.requirement,
                    plan_summary=str(plan.get("summary") or iteration.summary or ""),
                    outline=outline,
                    profile=None,
                    base_version=parent,
                    change_kind=iteration.change_kind,
                    requested_mode=None,
                    tool_results=tool_context["text"],
                    revision_note=iteration.revision_note,
                )
            except AppError:
                raise
            except AllProvidersFailedError as exc:
                raise ProviderError(
                    error_codes.STUDIO_ARTIFACT_FAILED, details=_provider_details(exc)
                ) from exc
            except Exception as exc:  # noqa: BLE001
                raise ProviderError(error_codes.STUDIO_ARTIFACT_FAILED) from exc
    finally:
        await _save_resume_usage(db, user.id, "artifact", usage_token)
    if generated["pending_confirmation"] is not None:
        # 恢复生成同样不能静默整页重做：交由调用方在界面上确认。
        raise _needs_confirmation(
            generated["pending_confirmation"], iteration_id=iteration.id
        )
    artifact_html = generated["html"]
    generation_mode = generated["generation_mode"]
    fallback_reason = generated["fallback_reason"]
    context_manifest = generated["context_manifest"]
    # 恢复生成同样落库功能快照：从 Outline 与契约产出，不依赖事后推导。
    resume_contract = artifact_contract.contract_from_outline(outline)
    feature_snapshot = feature_contract.build_snapshot(outline, resume_contract)
    try:
        artifact_html = validate_artifact_html(artifact_html)
    except ValueError as exc:
        await orchestrator.mark_failed(
            "artifact", error_code=error_codes.STUDIO_ARTIFACT_INVALID
        )
        raise ProviderError(
            error_codes.STUDIO_ARTIFACT_INVALID, details={"reason": str(exc)}
        ) from exc
    await _emit_review(None, orchestrator, artifact_html, source="resume")

    latest_no = await db.scalar(
        select(func.max(Studio_versions.internal_version_no)).where(
            Studio_versions.project_id == project.id,
            Studio_versions.user_id == user.id,
        )
    )
    next_no = int(latest_no or 0) + 1
    title = str(outline.get("title") or "原型")
    label = title
    version = Studio_versions(
        user_id=user.id,
        project_id=project.id,
        internal_version_no=next_no,
        label=label,
        plan_summary=str(plan.get("summary") or iteration.summary or ""),
        iteration_id=iteration.id,
        parent_version_id=iteration.parent_version_id,
        outline_json=dumps_json(outline),
        feature_snapshot=dumps_json(feature_snapshot),
        change_kind=iteration.change_kind,
        generation_mode=generation_mode,
    )
    # 2.0：正文写入 Git（commit + tag + 当前 ref），数据库只存快照元数据。
    snapshot_fields = _commit_artifact_to_git(user.id, project.id, artifact_html)
    for field, value in snapshot_fields.items():
        setattr(version, field, value)
    version.snapshot_state = "ready"
    db.add(version)
    await db.flush()
    await StudioIterationsService(db).set_result_version(
        iteration.id, version.id, user_id=user.id, project_id=project.id
    )
    await _record_contract_revision(
        db,
        user_id=user.id,
        project_id=project.id,
        version_id=version.id,
        iteration_id=iteration.id,
        source=contract_revision.SOURCE_GENERATION,
        actor=contract_revision.ACTOR_GENERATOR,
        parent=artifact_contract.contract_from_version(parent),
        current=resume_contract,
    )
    await orchestrator.attach_version(version.id)
    await StudioIterationsService(db).update_iteration(
        iteration.id,
        user_id=user.id,
        project_id=project.id,
        summary=label,
        feature_snapshot={"snapshot": feature_snapshot, "coverage": None},
        context_manifest=_mark_generation(
            context_manifest,
            generation_mode,
            fallback_reason,
            previous=iteration.context_manifest_dict()
            if isinstance(iteration.context_manifest_dict(), dict)
            else None,
        ),
    )
    await _commit(db)
    return version.id


@router.get(
    "/projects/{project_id}/checkpoints/{iteration_id}", response_model=CheckpointOut
)
async def get_checkpoint(
    project_id: int,
    iteration_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CheckpointOut:
    """返回步骤状态与下一个恢复起点；开关关闭或越权统一 404。"""
    iteration = await _load_checkpoint_iteration(
        db, user_id=current_user.id, project_id=project_id, iteration_id=iteration_id
    )
    store = _checkpoint_store(
        db, user_id=current_user.id, project_id=project_id, iteration_id=iteration_id
    )
    rows = await store.steps()
    resume = studio_checkpoints.resume_stage(
        rows,
        has_plan=iteration.plan_payload() is not None,
        has_outline=iteration.outline_payload() is not None,
        has_version=iteration.result_version_id is not None,
    )
    return CheckpointOut(
        iteration_id=iteration.id,
        resume_stage=resume,
        steps=[
            CheckpointStepOut(
                id=row.id,
                stage=row.stage,
                status=row.status,
                attempt=row.attempt,
                error_code=row.error_code,
                payload=store.payload_of(row),
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in rows
        ],
    )


@router.post(
    "/projects/{project_id}/checkpoints/{iteration_id}/resume",
    response_model=CheckpointResumeResponse,
)
async def resume_checkpoint(
    project_id: int,
    iteration_id: int,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CheckpointResumeResponse:
    """从最后一个成功阶段继续；重复恢复幂等，不重复创建版本。"""
    iteration = await _load_checkpoint_iteration(
        db, user_id=current_user.id, project_id=project_id, iteration_id=iteration_id
    )
    project = await _load_project(db, project_id, current_user.id)
    store = _checkpoint_store(
        db, user_id=current_user.id, project_id=project_id, iteration_id=iteration_id
    )
    rows = await store.steps()
    stage = studio_checkpoints.resume_stage(
        rows,
        has_plan=iteration.plan_payload() is not None,
        has_outline=iteration.outline_payload() is not None,
        has_version=iteration.result_version_id is not None,
    )
    if stage is None:
        return CheckpointResumeResponse(
            iteration_id=iteration.id,
            resumed=False,
            stage="artifact",
            status="completed",
            version_id=iteration.result_version_id,
        )

    version_id: Optional[int] = None
    if stage == "plan":
        await _resume_plan(db, user=current_user, project=project, iteration=iteration)
    elif stage == "outline":
        await _resume_outline(db, user=current_user, project=project, iteration=iteration)
    else:
        version_id = await _resume_artifact(
            db, user=current_user, project=project, iteration=iteration
        )
    return CheckpointResumeResponse(
        iteration_id=iteration.id,
        resumed=True,
        stage=stage,
        status="completed",
        version_id=version_id,
    )
