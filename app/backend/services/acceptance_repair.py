"""Phase 20 第一批：验收失败后的定位与样式/脚本定向补丁。

本模块只做确定性工作：从失败断言定位受影响区域、解析并应用目标块补丁、
做结构校验与轮次预算判断。它不调用模型、不访问浏览器，也不修改验收语义；
无法定位、补丁非法或应用失败时返回明确原因，由路由回退整页重做。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from pydantic import ValidationError

from core.environment import get_env_int
from schemas.acceptance import AcceptanceRepairPatch, AcceptanceResult
from services import artifact_patching
from services.studio_validation import validate_artifact_html

TARGET_STYLE = "style"
TARGET_SCRIPT = "script"
TARGET_SECTION = "section"
TARGET_PAGE = "page"

STATUS_PLANNED = "planned"
STATUS_APPLIED = "applied"
STATUS_GENERATION_FAILED = "generation_failed"
STATUS_INVALID_PATCH = "invalid_patch"
STATUS_APPLY_FAILED = "apply_failed"
STATUS_NO_PREVIEW = "no_preview"
STATUS_PASSED = "passed"
STATUS_FAILED = "failed"
STATUS_UNVERIFIED = "unverified"
STATUS_SKIPPED = "skipped"

REASON_BLOCK_MISSING = "block_missing"
REASON_BLOCK_NOT_UNIQUE = "block_not_unique"
REASON_NO_FAILED_ASSERTION = "no_failed_assertion"
REASON_NO_DIRECTED_TARGET = "no_directed_target"
REASON_SECTION_REQUIRES_REBUILD = "section_requires_full_rebuild"
REASON_PATCH_UNCHANGED = "patch_unchanged"
REASON_PATCH_BREAKOUT = "patch_breakout"
REASON_PATCH_INVALID = "patch_invalid"
REASON_STRUCTURE_INVALID = "structure_invalid"
REASON_SECTION_STRUCTURE_CHANGED = "section_structure_changed"

ALLOWED_SCOPE = {
    TARGET_STYLE: "只允许修改 <style> 块内容；不得改动 HTML 结构、脚本与未受影响的页面内容",
    TARGET_SCRIPT: "只允许修改 <script> 块内容；不得改动 HTML 结构与样式",
    TARGET_SECTION: "只允许修改受影响 HTML 区块；本批未启用区块定向执行，需回退整页重做",
    TARGET_PAGE: "无法安全定向，需整页重做（沿用既有确认流）",
}

#: 行为类失败优先尝试脚本块；几何类失败优先尝试样式块。
_BEHAVIOR_PRIMITIVES = {"post_interaction", "persistence", "no_errors"}
_GEOMETRY_PRIMITIVE = "geometry"

_MAX_PATCH_CHARS = 20000
_DEFAULT_REPAIR_ROUNDS = 2
_MAX_REPAIR_ROUNDS = 2

_STYLE_BLOCK_RE = re.compile(r"(?is)<style\b[^>]*>(.*?)</style>")
_SCRIPT_BLOCK_RE = re.compile(r"(?is)<script\b([^>]*)>(.*?)</script>")
_SCRIPT_SRC_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
_PSEUDO_RE = re.compile(r"::?[A-Za-z-]+(?:\([^)]*\))?")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


class RepairPatchError(ValueError):
    """补丁无法解析、目标不匹配或包含结构逃逸。"""


class RepairApplyError(ValueError):
    """补丁无法安全应用到父 HTML。"""


@dataclass
class BlockLocation:
    target: str
    content: str
    content_start: int
    content_end: int


@dataclass
class RepairPlan:
    """可审计的修复计划；``parent_block`` 只用于生成，不落审计。"""

    target: str
    reason: str
    allowed_scope: str
    failed_assertion_ids: List[str] = field(default_factory=list)
    selectors: List[str] = field(default_factory=list)
    section_key: Optional[str] = None
    failed_evidence: List[Dict[str, Any]] = field(default_factory=list)
    parent_block: str = ""
    block_reason: Optional[str] = None

    @property
    def directed(self) -> bool:
        return self.target in (TARGET_STYLE, TARGET_SCRIPT) and bool(self.parent_block.strip())

    def to_dict(self) -> Dict[str, Any]:
        """审计用快照：只包含定位结论与最小证据，不含 HTML 正文。"""
        payload = {
            "target": self.target,
            "reason": self.reason,
            "allowed_scope": self.allowed_scope,
            "failed_assertion_ids": list(self.failed_assertion_ids),
            "selectors": list(self.selectors),
            "failed_evidence": list(self.failed_evidence),
        }
        if self.section_key:
            payload["section_key"] = self.section_key
        if self.block_reason:
            payload["block_reason"] = self.block_reason
        return payload


def repair_rounds() -> int:
    """定向修复轮次上限：默认且最多 2 轮，取 0 可关闭。"""
    raw = get_env_int(
        "STUDIO_ACCEPTANCE_REPAIR_ROUNDS", default=_DEFAULT_REPAIR_ROUNDS
    )
    return max(0, min(_MAX_REPAIR_ROUNDS, raw))


def locate_block(html: str, target: str) -> tuple[Optional[BlockLocation], Optional[str]]:
    """定位唯一的样式或脚本块；缺失或不唯一都返回原因，不做猜测。"""
    source = html or ""
    if target == TARGET_STYLE:
        matches = list(_STYLE_BLOCK_RE.finditer(source))
        if not matches:
            return None, REASON_BLOCK_MISSING
        if len(matches) > 1:
            return None, REASON_BLOCK_NOT_UNIQUE
        match = matches[0]
        return (
            BlockLocation(
                target=target,
                content=match.group(1) or "",
                content_start=match.start(1),
                content_end=match.end(1),
            ),
            None,
        )
    if target == TARGET_SCRIPT:
        matches = list(_SCRIPT_BLOCK_RE.finditer(source))
        if not matches:
            return None, REASON_BLOCK_MISSING
        inline = [
            match for match in matches if not _SCRIPT_SRC_RE.search(match.group(1) or "")
        ]
        if len(matches) != 1 or len(inline) != 1:
            return None, REASON_BLOCK_NOT_UNIQUE
        match = inline[0]
        return (
            BlockLocation(
                target=target,
                content=match.group(2) or "",
                content_start=match.start(2),
                content_end=match.end(2),
            ),
            None,
        )
    return None, REASON_NO_DIRECTED_TARGET


def _selector_token(selector: Optional[str]) -> str:
    token = (selector or "").strip()
    if not token:
        return ""
    token = _PSEUDO_RE.sub("", token)
    token = token.split(",")[0].strip()
    token = token.split()[0] if token.split() else token
    token = token.lstrip("#.")
    return token.strip()


def _find_section_key(html: str, selectors: Sequence[str]) -> Optional[str]:
    tokens = [token for token in (_selector_token(item) for item in selectors) if token]
    if not tokens:
        return None
    try:
        sections = artifact_patching.parse_marked_sections(html)
    except artifact_patching.SectionMarkerError:
        return None
    matched = [
        section.key
        for section in sections
        if any(token in section.block for token in tokens)
    ]
    return matched[0] if len(matched) == 1 else None


def _failed_evidence(results: Sequence[AcceptanceResult]) -> List[Dict[str, Any]]:
    evidence = []
    for item in results:
        if item.passed:
            continue
        evidence.append(
            {
                "id": item.assertion_id,
                "selector": item.selector,
                "expected": item.expected,
                "actual": item.actual,
                "error": item.error,
            }
        )
        if len(evidence) >= 5:
            break
    return evidence


def plan_repair(html: str, results: Sequence[AcceptanceResult]) -> RepairPlan:
    """按失败断言定位受影响区域，返回可审计的修复计划。

    规则（确定性、宁可回退不猜测）：
    1. 行为类失败（交互后状态 / 持久化 / 无报错）优先定位唯一 ``<script>``；
    2. 几何类失败优先定位唯一 ``<style>``；
    3. 其余失败尝试用选择器定位唯一带标记的 HTML 区块；
    4. 无法唯一定位时回退整页，并记录原因。
    """
    failed = [item for item in results if not item.passed]
    if not failed:
        return RepairPlan(
            target=TARGET_PAGE,
            reason=REASON_NO_FAILED_ASSERTION,
            allowed_scope=ALLOWED_SCOPE[TARGET_PAGE],
        )

    evidence = _failed_evidence(failed)
    failed_ids = [str(item.assertion_id) for item in failed if item.assertion_id]
    selectors = list(
        dict.fromkeys(
            str(item.selector) for item in failed if item.selector and str(item.selector).strip()
        )
    )
    primitives = {item.primitive for item in failed}

    def page(reason: str, block_reason: Optional[str] = None) -> RepairPlan:
        section_key = _find_section_key(html, selectors)
        if section_key and reason == REASON_NO_DIRECTED_TARGET:
            return RepairPlan(
                target=TARGET_SECTION,
                reason=REASON_SECTION_REQUIRES_REBUILD,
                allowed_scope=ALLOWED_SCOPE[TARGET_SECTION],
                failed_assertion_ids=failed_ids,
                selectors=selectors,
                section_key=section_key,
                failed_evidence=evidence,
            )
        return RepairPlan(
            target=TARGET_PAGE,
            reason=reason,
            allowed_scope=ALLOWED_SCOPE[TARGET_PAGE],
            failed_assertion_ids=failed_ids,
            selectors=selectors,
            failed_evidence=evidence,
            block_reason=block_reason,
        )

    if primitives & _BEHAVIOR_PRIMITIVES:
        location, block_reason = locate_block(html, TARGET_SCRIPT)
        if location is None:
            return page(f"script_unavailable:{block_reason}", block_reason)
        return RepairPlan(
            target=TARGET_SCRIPT,
            reason="behavior_failed",
            allowed_scope=ALLOWED_SCOPE[TARGET_SCRIPT],
            failed_assertion_ids=failed_ids,
            selectors=selectors,
            failed_evidence=evidence,
            parent_block=location.content,
        )

    if _GEOMETRY_PRIMITIVE in primitives:
        location, block_reason = locate_block(html, TARGET_STYLE)
        if location is None:
            return page(f"style_unavailable:{block_reason}", block_reason)
        return RepairPlan(
            target=TARGET_STYLE,
            reason="geometry_failed",
            allowed_scope=ALLOWED_SCOPE[TARGET_STYLE],
            failed_assertion_ids=failed_ids,
            selectors=selectors,
            failed_evidence=evidence,
            parent_block=location.content,
        )

    return page(REASON_NO_DIRECTED_TARGET)


def _loads_patch_payload(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        raise RepairPatchError(REASON_PATCH_INVALID)
    text = raw.strip()
    fence = _JSON_FENCE_RE.search(text)
    if fence:
        text = fence.group(1).strip()
    try:
        payload = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise RepairPatchError(REASON_PATCH_INVALID) from exc
    if not isinstance(payload, dict):
        raise RepairPatchError(REASON_PATCH_INVALID)
    return payload


def parse_patch(raw: Any, expected_target: str) -> AcceptanceRepairPatch:
    """解析模型补丁：必须是 JSON 对象、目标一致且不包含闭合标签逃逸。"""
    payload = _loads_patch_payload(raw)
    try:
        patch = AcceptanceRepairPatch.model_validate(payload)
    except ValidationError as exc:
        raise RepairPatchError(REASON_PATCH_INVALID) from exc
    if patch.target != expected_target:
        raise RepairPatchError("patch_target_mismatch")
    if len(patch.content) > _MAX_PATCH_CHARS:
        raise RepairPatchError("patch_too_large")
    lowered = patch.content.lower()
    if "</style>" in lowered or "</script>" in lowered:
        raise RepairPatchError(REASON_PATCH_BREAKOUT)
    return patch


def apply_patch(html: str, patch: AcceptanceRepairPatch) -> str:
    """把补丁应用到唯一的样式/脚本块，并做结构与标记校验。"""
    location, block_reason = locate_block(html, patch.target)
    if location is None:
        raise RepairApplyError(block_reason or REASON_BLOCK_MISSING)
    if patch.content.strip() == (location.content or "").strip():
        raise RepairApplyError(REASON_PATCH_UNCHANGED)
    result = html[: location.content_start] + patch.content + html[location.content_end :]
    try:
        validate_artifact_html(result)
    except ValueError as exc:
        raise RepairApplyError(REASON_STRUCTURE_INVALID) from exc

    if artifact_patching.has_valid_section_markers(html):
        try:
            before = [section.key for section in artifact_patching.parse_marked_sections(html)]
            after = [section.key for section in artifact_patching.parse_marked_sections(result)]
        except artifact_patching.SectionMarkerError as exc:
            raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED) from exc
        if before != after:
            raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED)
    return result
