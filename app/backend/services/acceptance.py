"""Phase 19：验收编排与版本门禁。

职责：推导断言 → 在沙箱 preview_url 上执行 → 差分/回归判定 → 落报告 →
返回门禁结论。只决定项目 ``current_version`` 是否推进，不负责发布。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core import error_codes
from core.environment import get_env_int
from core.exceptions import ConflictError
from models.acceptance_report import AcceptanceReport
from schemas.acceptance import AcceptanceAssertion, AcceptanceResult
from services import acceptance_assertions, acceptance_runner

STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_UNVERIFIED = "unverified"
STATUS_NOT_APPLICABLE = "not_applicable"
STATUS_SKIPPED = "skipped"

MODE_ENFORCE = "enforce"
MODE_OFF = "off"

_DEFAULT_TOTAL_TIMEOUT_MS = 30_000
_DEFAULT_ASSERTION_TIMEOUT_MS = 8_000
_DEFAULT_MAX_CONCURRENCY = 1
_DEFAULT_RETRY_LIMIT = 1
#: 自动重试只允许一次；即使配置更大也会被压回 1，避免无限重试。
_MAX_RETRY_LIMIT = 1

REASON_ASSERTION_REMOVAL = "assertion_removal_required"
#: 手动编辑继承自父版本的行为断言失败：降级为 unverified，确认一次即可推进。
REASON_MANUAL_EDIT_REGRESSION = "manual_edit_regression_failed"

logger = logging.getLogger(__name__)

_semaphore: Optional[asyncio.Semaphore] = None
_semaphore_limit = 0


def mode() -> str:
    raw = (os.environ.get("STUDIO_ACCEPTANCE_MODE") or MODE_ENFORCE).strip().lower()
    return MODE_OFF if raw == MODE_OFF else MODE_ENFORCE


def enabled() -> bool:
    return mode() == MODE_ENFORCE


def total_timeout_ms() -> int:
    return max(1000, get_env_int("STUDIO_ACCEPTANCE_TOTAL_TIMEOUT_MS", default=_DEFAULT_TOTAL_TIMEOUT_MS))


def assertion_timeout_ms() -> int:
    return max(500, get_env_int("STUDIO_ACCEPTANCE_ASSERTION_TIMEOUT_MS", default=_DEFAULT_ASSERTION_TIMEOUT_MS))


def retry_limit() -> int:
    """带失败证据自动重试的次数上限；默认且最多 1 次，取 0 可关闭。"""
    raw = get_env_int("STUDIO_ACCEPTANCE_RETRY_LIMIT", default=_DEFAULT_RETRY_LIMIT)
    return max(0, min(_MAX_RETRY_LIMIT, raw))


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore, _semaphore_limit
    limit = max(1, get_env_int("STUDIO_ACCEPTANCE_MAX_CONCURRENCY", default=_DEFAULT_MAX_CONCURRENCY))
    if _semaphore is None or _semaphore_limit != limit:
        _semaphore = asyncio.Semaphore(limit)
        _semaphore_limit = limit
    return _semaphore


@dataclass
class GateOutcome:
    status: str
    assertions: List[AcceptanceAssertion] = field(default_factory=list)
    results: List[AcceptanceResult] = field(default_factory=list)
    runner: str = ""
    duration_ms: int = 0
    report_id: Optional[int] = None
    summary: str = ""
    blocked: bool = False
    reason: Optional[str] = None
    #: 本次执行轮次（1 为首轮，2 为回注证据后的重试）。
    attempts: int = 1
    retried: bool = False
    #: 用户显式确认删除的回归断言（含删除原因），仅用于审计与展示。
    deleted_assertions: List[Dict[str, Any]] = field(default_factory=list)
    #: 因契约值变化而被取代的父断言；不执行，但必须写入审计，不能静默删除。
    superseded_assertions: List[Dict[str, Any]] = field(default_factory=list)
    #: 产物缺失的契约必需选择器；用于 409 明确告知缺哪个选择器。
    missing_selectors: List[str] = field(default_factory=list)

    @property
    def allow(self) -> bool:
        return not self.blocked


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _loads_assertions(raw: Optional[str]) -> List[AcceptanceAssertion]:
    try:
        payload = json.loads(raw or "[]")
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, list):
        return []
    assertions: List[AcceptanceAssertion] = []
    for item in payload:
        try:
            assertions.append(AcceptanceAssertion.model_validate(item))
        except Exception:  # noqa: BLE001 - 历史报告形状不符时跳过
            continue
    return assertions


async def load_parent_assertions(
    db: AsyncSession, *, user_id: str, parent_version: Any
) -> List[AcceptanceAssertion]:
    """读取父版本最近一次 passed 报告的断言，作为回归集来源。

    N1：报告必须绑定父版本当前内容的 ``content_sha256`` 才可复用；指纹缺失或
    不一致说明报告对不上内容，返回空集（不重用旧断言，也不据此判通过）。
    """
    version_id = getattr(parent_version, "id", None)
    parent_sha = getattr(parent_version, "content_sha256", None)
    if version_id is None or not parent_sha:
        return []
    row = await db.scalar(
        select(AcceptanceReport)
        .where(
            AcceptanceReport.user_id == user_id,
            AcceptanceReport.version_id == version_id,
            AcceptanceReport.status == STATUS_PASSED,
        )
        .order_by(AcceptanceReport.id.desc())
        .limit(1)
    )
    if row is None or (row.content_sha256 or None) != parent_sha:
        return []
    return [item.model_copy(update={"origin": "regression"}) for item in _loads_assertions(row.assertions_json)]


def _summary(status: str, results: Sequence[AcceptanceResult], reason: Optional[str] = None) -> str:
    total = len(results)
    passed = sum(1 for item in results if item.passed)
    if status == STATUS_PASSED:
        return f"行为验收通过 {passed}/{total}"
    if status == STATUS_FAILED:
        return f"行为验收失败 {total - passed}/{total}"
    if status == STATUS_UNVERIFIED:
        if reason == REASON_ASSERTION_REMOVAL:
            return "本次改动删除了父版本的回归断言，需人工确认后才能继续验收"
        if reason == REASON_MANUAL_EDIT_REGRESSION:
            return "手动编辑未通过父版本继承的行为断言，已降级为未验证，确认一次后可推进"
        return f"行为验收未执行（{reason or '验收环境不可用'}）"
    if status == STATUS_NOT_APPLICABLE:
        if results:
            return f"未新增可验收行为，回归 {passed}/{total} 通过，需人工确认"
        return "本次改动没有可执行断言，需人工确认"
    return ""


def _failed_evidence(results: Sequence[AcceptanceResult]) -> List[Dict[str, Any]]:
    return [
        {
            "id": item.assertion_id,
            "primitive": item.primitive,
            "origin": item.origin,
            "selector": item.selector,
            "expected": item.expected,
            "actual": item.actual,
            "error": item.error,
        }
        for item in results
        if not item.passed
    ][:5]


def retry_evidence_text(results: Sequence[AcceptanceResult]) -> str:
    """把失败断言的最小证据拼成回注生成链路的结构化文本。

    只包含断言 id、选择器、期望、实际与错误摘要，不带 HTML、截图或堆栈。
    """
    lines = []
    for item in results:
        if item.passed:
            continue
        lines.append(
            "- [{}] 选择器 {}：期望 {}，实际 {}，错误 {}".format(
                item.assertion_id,
                item.selector or "未记录",
                _evidence_value(item.expected),
                _evidence_value(item.actual),
                item.error or "未记录",
            )
        )
        if len(lines) >= 5:
            break
    if not lines:
        return ""
    return (
        "上一次生成未通过行为验收，失败断言如下。请在保持其它功能与视觉不变的前提下"
        "修复这些具体行为，而不是只改页面文案：\n" + "\n".join(lines)
    )


def with_evidence(requirement: str, evidence: str) -> str:
    """重试请求文本：保留原需求，把最小证据追加为修复约束。"""
    if not evidence:
        return requirement
    return f"{requirement}\n\n验收失败证据（必须逐条修复）：\n{evidence}"


def _evidence_value(value: Any) -> str:
    if value is None:
        return "未记录"
    if isinstance(value, str):
        return value[:160]
    return json.dumps(value, ensure_ascii=False)[:160]


def _deleted_assertion_payload(assertions: Sequence[AcceptanceAssertion], reason: str) -> List[Dict[str, Any]]:
    return [
        {
            "id": item.id,
            "primitive": item.primitive,
            "target": item.target,
            "source_quote": item.source_quote,
            "reason": reason,
        }
        for item in assertions
    ]



async def _persist_report(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    version_id: Optional[int],
    content_sha256: Optional[str],
    status: str,
    assertions: Sequence[AcceptanceAssertion],
    results: Sequence[AcceptanceResult],
    runner: str,
    duration_ms: int,
    attempt: int = 1,
    retry_of_report_id: Optional[int] = None,
    deleted_assertions: Optional[Sequence[Dict[str, Any]]] = None,
) -> int:
    report = AcceptanceReport(
        user_id=user_id,
        project_id=project_id,
        iteration_id=iteration_id,
        version_id=version_id,
        content_sha256=content_sha256,
        status=status,
        assertions_json=_dumps([item.model_dump() for item in assertions]),
        results_json=_dumps([item.model_dump() for item in results]),
        runner=runner[:64],
        duration_ms=max(0, int(duration_ms)),
        attempt=max(1, int(attempt)),
        retry_of_report_id=retry_of_report_id,
        deleted_assertions_json=_dumps(list(deleted_assertions or [])),
    )
    db.add(report)
    await db.flush()
    return report.id


def _as_map(results: Sequence[AcceptanceResult]) -> Dict[str, AcceptanceResult]:
    return {item.assertion_id: item for item in results}


def _missing_results(
    assertions: Sequence[AcceptanceAssertion], results: Sequence[AcceptanceResult], *, origin: str
) -> List[AcceptanceResult]:
    existing = {item.assertion_id for item in results}
    missing = []
    for assertion in assertions:
        if assertion.id in existing:
            continue
        missing.append(
            AcceptanceResult(
                assertion_id=assertion.id,
                primitive=assertion.primitive,
                origin=origin,
                passed=False,
                selector=assertion.target or None,
                error="runner_result_missing",
            )
        )
    return missing


async def evaluate(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    iteration_id: Optional[int],
    version: Any,
    base_version: Any,
    requirement: str,
    revision_note: str,
    preview_url: Optional[str],
    parent_preview_loader: Optional[Callable[[Any], Awaitable[Optional[str]]]] = None,
    confirm: bool = False,
    runner: Optional[acceptance_runner.AcceptanceRunner] = None,
    outline: Optional[Dict[str, Any]] = None,
    contract: Any = None,
    attempt: int = 1,
    retry_of_report_id: Optional[int] = None,
    remove_assertion_ids: Sequence[str] = (),
    confirm_assertion_removal: bool = False,
    assertion_completer: Optional[Callable[[], Awaitable[Any]]] = None,
    manual_edit: bool = False,
) -> GateOutcome:
    """执行验收并返回门禁结论；不会修改 ``project.current_version``。

    ``remove_assertion_ids`` 指向父版本已验收的回归断言；删除必须先经
    ``confirm_assertion_removal`` 显式确认，未确认时记 ``unverified`` 并阻断。
    ``assertion_completer`` 仅在确定性规则推导不出断言时调用，返回原始模型
    输出；校验失败或超过 5 条时回退确定性规则。
    ``manual_edit`` 为 True 时，仅由父版本继承的回归断言失败降级为
    ``unverified``（显式确认一次可推进），新增断言的失败仍然阻断。
    """
    if not enabled():
        return GateOutcome(status=STATUS_SKIPPED, summary="")

    started = time.monotonic()
    attempt = max(1, int(attempt))
    #: 报告绑定版本当前内容指纹；内容与报告对不上时不重用、不判通过。
    content_sha256 = getattr(version, "content_sha256", None)
    derived = acceptance_assertions.derive_assertions(
        requirement=requirement,
        revision_note=revision_note,
        parent_version=base_version,
        outline=outline,
        contract=contract,
    )
    # 契约选择器是生成前置条件：缺失直接失败，不允许退化成 not_applicable。
    preflight = acceptance_assertions.selector_preflight_assertions(contract)
    derived = preflight + derived
    preflight_ids = {item.id for item in preflight}
    parent_accepted = await load_parent_assertions(
        db, user_id=user_id, parent_version=base_version
    )
    deleted_assertions: List[Dict[str, Any]] = []
    if remove_assertion_ids:
        remove_ids = {str(item) for item in remove_assertion_ids if item}
        deleted_source = [item for item in parent_accepted if item.id in remove_ids]
        if deleted_source:
            deleted_assertions = _deleted_assertion_payload(
                deleted_source, "用户请求删除回归断言"
            )
            parent_accepted = [item for item in parent_accepted if item.id not in remove_ids]
            # 同一行为本轮即使还能确定性推导，也按“已删除”处理，不再执行或复查。
            derived = [item for item in derived if item.id not in remove_ids]

    # 规则优先：确定性推导为空时才请模型补全；失败、超限或全部不可追溯时
    # 保持空集，由后续 not_applicable 流程要求人工确认。
    if not derived and assertion_completer is not None:
        raw_assertions: Any = []
        try:
            raw_assertions = await assertion_completer()
        except Exception:  # noqa: BLE001 - 模型补全失败必须回退确定性规则
            logger.warning("模型断言补全失败，回退确定性规则", exc_info=True)
        if raw_assertions:
            derived = acceptance_assertions.normalize_model_assertions(
                raw_assertions,
                requirement=requirement,
                revision_note=revision_note,
                parent_version=base_version,
                outline=outline,
                strict_limit=True,
            )
        if not derived:
            logger.info("模型断言补全为空或无效，回退确定性规则")

    fresh, regression, superseded = acceptance_assertions.classify_assertions_with_superseded(
        derived, parent_accepted
    )
    superseded_payload = [
        {
            "id": item.id,
            "primitive": item.primitive,
            "target": item.target,
            "expectation": item.expectation.model_dump(mode="json"),
            "reason": "superseded_by_contract",
        }
        for item in superseded
    ]
    combined = fresh + regression

    if deleted_assertions and not confirm_assertion_removal:
        duration_ms = int((time.monotonic() - started) * 1000)
        report_id = await _persist_report(
            db,
            user_id=user_id,
            project_id=project_id,
            iteration_id=iteration_id,
            version_id=getattr(version, "id", None),
            content_sha256=content_sha256,
            status=STATUS_UNVERIFIED,
            assertions=combined,
            results=[],
            runner=acceptance_runner.get_runner().name,
            duration_ms=duration_ms,
            attempt=attempt,
            retry_of_report_id=retry_of_report_id,
            deleted_assertions=deleted_assertions,
        )
        return GateOutcome(
            status=STATUS_UNVERIFIED,
            assertions=combined,
            duration_ms=duration_ms,
            report_id=report_id,
            summary=_summary(STATUS_UNVERIFIED, [], REASON_ASSERTION_REMOVAL),
            blocked=True,
            reason=REASON_ASSERTION_REMOVAL,
            attempts=attempt,
            deleted_assertions=deleted_assertions,
            superseded_assertions=superseded_payload,
        )

    if not derived and not parent_accepted:
        duration_ms = int((time.monotonic() - started) * 1000)
        report_id = await _persist_report(
            db,
            user_id=user_id,
            project_id=project_id,
            iteration_id=iteration_id,
            version_id=getattr(version, "id", None),
            content_sha256=content_sha256,
            status=STATUS_NOT_APPLICABLE,
            assertions=[],
            results=[],
            runner=acceptance_runner.get_runner().name,
            duration_ms=duration_ms,
            attempt=attempt,
            retry_of_report_id=retry_of_report_id,
            deleted_assertions=deleted_assertions,
        )
        return GateOutcome(
            status=STATUS_NOT_APPLICABLE,
            duration_ms=duration_ms,
            report_id=report_id,
            summary=_summary(STATUS_NOT_APPLICABLE, []),
            blocked=not confirm,
            reason="not_applicable",
            attempts=attempt,
            deleted_assertions=deleted_assertions,
            superseded_assertions=superseded_payload,
        )

    if not acceptance_runner.is_local_url(preview_url):
        duration_ms = int((time.monotonic() - started) * 1000)
        report_id = await _persist_report(
            db,
            user_id=user_id,
            project_id=project_id,
            iteration_id=iteration_id,
            version_id=getattr(version, "id", None),
            content_sha256=content_sha256,
            status=STATUS_UNVERIFIED,
            assertions=combined,
            results=[],
            runner=acceptance_runner.get_runner().name,
            duration_ms=duration_ms,
            attempt=attempt,
            retry_of_report_id=retry_of_report_id,
            deleted_assertions=deleted_assertions,
        )
        return GateOutcome(
            status=STATUS_UNVERIFIED,
            assertions=combined,
            duration_ms=duration_ms,
            report_id=report_id,
            summary=_summary(STATUS_UNVERIFIED, [], "preview_unavailable"),
            blocked=not confirm,
            reason="preview_unavailable",
            attempts=attempt,
            deleted_assertions=deleted_assertions,
            superseded_assertions=superseded_payload,
        )

    active_runner = runner or acceptance_runner.get_runner()
    results: List[AcceptanceResult] = []
    unverified_reason: Optional[str] = None

    async with _get_semaphore():
        child_outcome = await acceptance_runner.run_async(
            active_runner,
            preview_url,
            combined,
            total_timeout_ms=total_timeout_ms(),
            assertion_timeout_ms=assertion_timeout_ms(),
        )
        if child_outcome.status != "ok":
            unverified_reason = child_outcome.reason or "runner_unavailable"
        else:
            results = list(child_outcome.results)
            results.extend(_missing_results(combined, results, origin="new"))

            if fresh and base_version is not None and parent_accepted:
                parent_url = None
                if parent_preview_loader is not None:
                    parent_url = await parent_preview_loader(base_version)
                if not acceptance_runner.is_local_url(parent_url):
                    unverified_reason = "parent_preview_unavailable"
                else:
                    parent_outcome = await acceptance_runner.run_async(
                        active_runner,
                        parent_url,
                        fresh,
                        total_timeout_ms=total_timeout_ms(),
                        assertion_timeout_ms=assertion_timeout_ms(),
                    )
                    if parent_outcome.status != "ok":
                        unverified_reason = parent_outcome.reason or "parent_runner_unavailable"
                    else:
                        parent_map = _as_map(parent_outcome.results)
                        child_map = _as_map(results)
                        for assertion in fresh:
                            # 契约选择器是生成前置条件，与父版本无关，不参与差分判定。
                            if assertion.id in preflight_ids:
                                continue
                            child_result = child_map.get(assertion.id)
                            parent_result = parent_map.get(assertion.id)
                            if child_result is None:
                                continue
                            passed, reason = acceptance_assertions.differential_verdict(
                                parent_passed=None if parent_result is None else parent_result.passed,
                                child_passed=child_result.passed,
                            )
                            if not passed:
                                child_result.passed = False
                                child_result.error = reason or "differential_failed"
                                child_result.expected = "父版本失败、子版本通过"
                                child_result.actual = (
                                    "父版本未执行"
                                    if parent_result is None
                                    else ("父版本通过" if parent_result.passed else "子版本失败")
                                )

    not_applicable = [item for item in results if getattr(item, "not_applicable", False)]
    hard_failures = [
        item for item in results if not item.passed and not getattr(item, "not_applicable", False)
    ]
    if not_applicable and not hard_failures:
        # 契约声明的选择器在页面上不存在：不猜、不判通过，按未验证处理。
        unverified_reason = "assertions_not_applicable"

    duration_ms = int((time.monotonic() - started) * 1000)
    if unverified_reason is not None:
        report_id = await _persist_report(
            db,
            user_id=user_id,
            project_id=project_id,
            iteration_id=iteration_id,
            version_id=getattr(version, "id", None),
            content_sha256=content_sha256,
            status=STATUS_UNVERIFIED,
            assertions=combined,
            results=results,
            runner=active_runner.name,
            duration_ms=duration_ms,
            attempt=attempt,
            retry_of_report_id=retry_of_report_id,
            deleted_assertions=deleted_assertions,
        )
        return GateOutcome(
            status=STATUS_UNVERIFIED,
            assertions=combined,
            results=results,
            runner=active_runner.name,
            duration_ms=duration_ms,
            report_id=report_id,
            summary=_summary(STATUS_UNVERIFIED, results, unverified_reason),
            blocked=not confirm,
            reason=unverified_reason,
            attempts=attempt,
            deleted_assertions=deleted_assertions,
            superseded_assertions=superseded_payload,
        )

    failed = [item for item in results if not item.passed]
    missing_selectors = [
        item.selector
        for item in failed
        if item.assertion_id in preflight_ids and item.selector
    ]
    #: 手动编辑等于用户授权改契约：仅“继承自父版本”的回归断言失败降级为
    #: unverified（确认一次可推进）；新增断言失败与硬校验失败仍阻断。
    downgraded = bool(failed) and manual_edit and all(
        item.origin == "regression" for item in failed
    )
    if downgraded:
        status = STATUS_UNVERIFIED
    elif failed:
        status = STATUS_FAILED
    elif derived:
        status = STATUS_PASSED
    else:
        status = STATUS_NOT_APPLICABLE
    report_id = await _persist_report(
        db,
        user_id=user_id,
        project_id=project_id,
        iteration_id=iteration_id,
        version_id=getattr(version, "id", None),
        content_sha256=content_sha256,
        status=status,
        assertions=combined,
        results=results,
        runner=active_runner.name,
        duration_ms=duration_ms,
        attempt=attempt,
        retry_of_report_id=retry_of_report_id,
        deleted_assertions=deleted_assertions,
    )
    reason = (
        REASON_MANUAL_EDIT_REGRESSION
        if downgraded
        else "assertion_failed"
        if status == STATUS_FAILED
        else ("not_applicable" if status == STATUS_NOT_APPLICABLE else None)
    )
    return GateOutcome(
        status=status,
        assertions=combined,
        results=results,
        runner=active_runner.name,
        duration_ms=duration_ms,
        report_id=report_id,
        summary=_summary(status, results, reason),
        blocked=(
            status == STATUS_FAILED
            or (status == STATUS_NOT_APPLICABLE and not confirm)
            or (status == STATUS_UNVERIFIED and not confirm)
        ),
        reason=reason,
        attempts=attempt,
        deleted_assertions=deleted_assertions,
        superseded_assertions=superseded_payload,
        missing_selectors=missing_selectors,
    )


def gate_error(outcome: GateOutcome) -> Optional[ConflictError]:
    """把被阻断的验收结论映射成 409；passed/skipped 返回 None。"""
    if not outcome.blocked:
        return None
    details = {
        "acceptance": {
            "status": outcome.status,
            "report_id": outcome.report_id,
            "runner": outcome.runner,
            "duration_ms": outcome.duration_ms,
            "reason": outcome.reason,
            "failed": _failed_evidence(outcome.results),
            "attempts": outcome.attempts,
            "retried": outcome.retried,
            "deleted": outcome.deleted_assertions,
            "superseded": outcome.superseded_assertions,
            "missing_selectors": outcome.missing_selectors,
        },
        "confirmable": outcome.status in (STATUS_UNVERIFIED, STATUS_NOT_APPLICABLE),
    }
    if outcome.status == STATUS_FAILED:
        if outcome.missing_selectors:
            message = "生成产物缺少契约声明的选择器：{}，新版本已保存为草稿。".format(
                "、".join(outcome.missing_selectors)
            )
        else:
            message = "本次改动未通过行为验收，新版本已保存为草稿。"
        return ConflictError(
            error_codes.STUDIO_ACCEPTANCE_FAILED,
            message=message,
            details=details,
        )
    if outcome.reason == REASON_ASSERTION_REMOVAL:
        return ConflictError(
            error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE,
            message="本次改动会删除父版本已验收的回归断言，需要你显式确认后才能继续。",
            details=details,
        )
    if outcome.reason == REASON_MANUAL_EDIT_REGRESSION:
        return ConflictError(
            error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE,
            message="手动编辑未通过父版本继承的行为断言，已降级为未验证；确认一次后可推进。",
            details=details,
        )
    if outcome.status == STATUS_NOT_APPLICABLE:
        return ConflictError(
            error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE,
            message="本次改动没有可执行的行为，需要你确认后才能继续。",
            details=details,
        )
    return ConflictError(
        error_codes.STUDIO_ACCEPTANCE_UNAVAILABLE,
        message="行为验收未能执行（预览或验收环境不可用），新版本已保存为草稿，需要你确认后才能继续。",
        details=details,
    )
