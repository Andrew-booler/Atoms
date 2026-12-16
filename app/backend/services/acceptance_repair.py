"""Phase 20：验收失败后的定位与定向补丁。

本模块只做确定性工作：从失败断言定位受影响区域、解析并应用目标块补丁、
做结构校验与轮次预算判断。它不调用模型、不访问浏览器，也不修改验收语义；
无法定位、补丁非法或应用失败时返回明确原因，由路由回退整页重做。

第一批覆盖单一内联 ``<style>`` / ``<script>``；第二批补充带标记 HTML 区块，
以及多内联块的稳定标记/失败选择器消歧。外链脚本与无法唯一消歧的多块仍回退
整页，不做猜测。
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
REASON_BLOCK_AMBIGUOUS = "block_ambiguous"
REASON_BLOCK_TOO_LARGE = "block_too_large"
REASON_SCRIPT_EXTERNAL = "script_external"
REASON_NO_FAILED_ASSERTION = "no_failed_assertion"
REASON_NO_DIRECTED_TARGET = "no_directed_target"
REASON_SECTION_MARKERS_MISSING = "section_markers_missing"
REASON_SECTION_NOT_FOUND = "section_not_found"
REASON_SECTION_AMBIGUOUS = "section_ambiguous"
REASON_SECTION_NO_SELECTOR = "section_no_selector"
REASON_PATCH_UNCHANGED = "patch_unchanged"
REASON_PATCH_BREAKOUT = "patch_breakout"
REASON_PATCH_INVALID = "patch_invalid"
REASON_SECTION_KEY_MISMATCH = "section_key_mismatch"
REASON_SECTION_UNCHANGED = "section_unchanged"
REASON_STRUCTURE_INVALID = "structure_invalid"
REASON_SECTION_STRUCTURE_CHANGED = "section_structure_changed"
REASON_BLOCK_CHANGED = "block_changed"

ALLOWED_SCOPE = {
    TARGET_STYLE: "只允许修改目标 <style> 块内容；不得改动 HTML 结构、脚本与未受影响的页面内容",
    TARGET_SCRIPT: "只允许修改目标 <script> 块内容；不得改动 HTML 结构与样式",
    TARGET_SECTION: "只允许修改受影响 HTML 区块内部；不得改动区块标记、其他区块、全局样式与脚本",
    TARGET_PAGE: "无法安全定向，需整页重做（沿用既有确认流）",
}

#: 行为类失败优先尝试脚本块；几何类失败优先尝试样式块。
_BEHAVIOR_PRIMITIVES = {"post_interaction", "persistence", "no_errors"}
_GEOMETRY_PRIMITIVE = "geometry"

_MAX_PATCH_CHARS = 20000
_MAX_DIRECTED_BLOCK_CHARS = 6000
_DEFAULT_REPAIR_ROUNDS = 2
_MAX_REPAIR_ROUNDS = 2

_STYLE_BLOCK_RE = re.compile(r"(?is)<style\b[^>]*>(.*?)</style>")
_SCRIPT_BLOCK_RE = re.compile(r"(?is)<script\b([^>]*)>(.*?)</script>")
_SCRIPT_SRC_RE = re.compile(r"\bsrc\s*=", re.IGNORECASE)
_STYLE_MARKER_RE = re.compile(
    r"<!--\s*atoms:style\s+id=\"?([A-Za-z0-9_\-\u4e00-\u9fff]+)\"?\s*-->"
)
_SCRIPT_MARKER_RE = re.compile(
    r"<!--\s*atoms:script\s+id=\"?([A-Za-z0-9_\-\u4e00-\u9fff]+)\"?\s*-->"
)
_OPEN_SECTION_MARKER_RE = re.compile(r"^<!--\s*atoms:section\b.*?-->", re.DOTALL)
_CLOSE_SECTION_MARKER_RE = re.compile(r"<!--\s*/atoms:section\s*-->\s*$", re.DOTALL)
_PSEUDO_RE = re.compile(r"::?[A-Za-z-]+(?:\([^)]*\))?")
_SELECTOR_TOKEN_RE = re.compile(r"[A-Za-z_\u4e00-\u9fff][A-Za-z0-9_\-\u4e00-\u9fff]{1,}")
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

#: 选择器里的通用标签/伪类词不作为消歧依据，避免多个块都命中。
_GENERIC_TOKENS = {
    "div",
    "span",
    "section",
    "main",
    "body",
    "html",
    "head",
    "button",
    "input",
    "class",
    "id",
    "data",
    "nth",
    "child",
    "first",
    "last",
    "not",
    "has",
}

_SECTION_FORBIDDEN = (
    "<!-- atoms:",
    "<!-- /atoms:",
    "atoms:section",
    "<body",
    "</body",
    "<html",
    "</html",
    "<head",
    "</head",
    "<script",
    "</script",
    "<style",
    "</style",
    "<link",
)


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
    index: int = 0
    block_id: Optional[str] = None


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
    block_index: Optional[int] = None
    block_id: Optional[str] = None
    content_start: Optional[int] = None
    content_end: Optional[int] = None

    @property
    def directed(self) -> bool:
        if self.target not in (TARGET_STYLE, TARGET_SCRIPT, TARGET_SECTION):
            return False
        if not self.parent_block.strip():
            return False
        return self.target != TARGET_SECTION or bool(self.section_key)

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
        if self.block_index is not None:
            payload["block_index"] = self.block_index
        if self.block_id:
            payload["block_id"] = self.block_id
        return payload


def repair_rounds() -> int:
    """定向修复轮次上限：默认且最多 2 轮，取 0 可关闭。"""
    raw = get_env_int(
        "STUDIO_ACCEPTANCE_REPAIR_ROUNDS", default=_DEFAULT_REPAIR_ROUNDS
    )
    return max(0, min(_MAX_REPAIR_ROUNDS, raw))


def _block_id_before(source: str, start: int, marker_re: re.Pattern) -> Optional[str]:
    window = source[max(0, start - 400) : start]
    matches = list(marker_re.finditer(window))
    if not matches:
        return None
    tail = window[matches[-1].end() :]
    if tail.strip():
        return None
    return matches[-1].group(1)


def _style_locations(source: str) -> List[BlockLocation]:
    locations = []
    for index, match in enumerate(_STYLE_BLOCK_RE.finditer(source)):
        locations.append(
            BlockLocation(
                target=TARGET_STYLE,
                content=match.group(1) or "",
                content_start=match.start(1),
                content_end=match.end(1),
                index=index,
                block_id=_block_id_before(source, match.start(), _STYLE_MARKER_RE),
            )
        )
    return locations


def _script_locations(source: str) -> tuple[List[BlockLocation], int]:
    locations = []
    external = 0
    for index, match in enumerate(_SCRIPT_BLOCK_RE.finditer(source)):
        attrs = match.group(1) or ""
        if _SCRIPT_SRC_RE.search(attrs):
            external += 1
            continue
        locations.append(
            BlockLocation(
                target=TARGET_SCRIPT,
                content=match.group(2) or "",
                content_start=match.start(2),
                content_end=match.end(2),
                index=index,
                block_id=_block_id_before(source, match.start(), _SCRIPT_MARKER_RE),
            )
        )
    return locations, external


def _selector_tokens(selectors: Sequence[str]) -> List[str]:
    tokens: List[str] = []
    for selector in selectors:
        text = _PSEUDO_RE.sub("", str(selector or ""))
        candidates = _SELECTOR_TOKEN_RE.findall(text)
        candidates.extend(re.findall(r"[\"']([^\"']{2,})[\"']", text))
        for token in candidates:
            if token.lower() in _GENERIC_TOKENS:
                continue
            if token not in tokens:
                tokens.append(token)
    return tokens


def _contains_token(text: str, token: str) -> bool:
    pattern = rf"(?<![\w-]){re.escape(token)}(?![\w-])"
    return re.search(pattern, text or "", re.IGNORECASE) is not None


def _choose_block(
    locations: Sequence[BlockLocation], selectors: Sequence[str]
) -> tuple[Optional[BlockLocation], Optional[str]]:
    tokens = _selector_tokens(selectors)
    if not tokens:
        return None, REASON_BLOCK_AMBIGUOUS
    scored = []
    for location in locations:
        haystack = location.content
        if location.block_id:
            haystack = f"{location.block_id}\n{haystack}"
        score = sum(1 for token in tokens if _contains_token(haystack, token))
        if location.block_id and any(
            location.block_id.lower() == token.lower() for token in tokens
        ):
            score += 2
        scored.append((score, location))
    best = max(score for score, _ in scored)
    if best <= 0:
        return None, REASON_BLOCK_AMBIGUOUS
    winners = [location for score, location in scored if score == best]
    if len(winners) != 1:
        return None, REASON_BLOCK_AMBIGUOUS
    return winners[0], None


def locate_block(
    html: str, target: str, *, selectors: Sequence[str] = ()
) -> tuple[Optional[BlockLocation], Optional[str]]:
    """定位目标样式/脚本块；多块时按失败选择器唯一消歧，否则返回原因。"""
    source = html or ""
    if target == TARGET_STYLE:
        locations = _style_locations(source)
        if not locations:
            return None, REASON_BLOCK_MISSING
        if len(locations) == 1:
            return locations[0], None
        return _choose_block(locations, selectors)
    if target == TARGET_SCRIPT:
        locations, external = _script_locations(source)
        if external:
            return None, REASON_SCRIPT_EXTERNAL
        if not locations:
            return None, REASON_BLOCK_MISSING
        if len(locations) == 1:
            return locations[0], None
        return _choose_block(locations, selectors)
    return None, REASON_NO_DIRECTED_TARGET


def _find_section(
    html: str, selectors: Sequence[str]
) -> tuple[Optional[artifact_patching.MarkedSection], Optional[str]]:
    try:
        sections = artifact_patching.parse_marked_sections(html)
    except artifact_patching.SectionMarkerError:
        return None, REASON_SECTION_MARKERS_MISSING
    tokens = _selector_tokens(selectors)
    if not tokens:
        return None, REASON_SECTION_NO_SELECTOR
    matched = [
        section
        for section in sections
        if any(
            _contains_token(f"{section.key}\n{section.inner}", token)
            for token in tokens
        )
    ]
    if len(matched) == 1:
        return matched[0], None
    if len(matched) > 1:
        return None, REASON_SECTION_AMBIGUOUS
    return None, REASON_SECTION_NOT_FOUND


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
    1. 行为类失败定位唯一可消歧的 ``<script>``；
    2. 几何类失败定位唯一可消歧的 ``<style>``；
    3. 其余失败定位唯一命中的带标记 HTML 区块；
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
        location, block_reason = locate_block(
            html, TARGET_SCRIPT, selectors=selectors
        )
        if location is None:
            return page(f"script_unavailable:{block_reason}", block_reason)
        if len(location.content) > _MAX_DIRECTED_BLOCK_CHARS:
            return page(
                f"script_unavailable:{REASON_BLOCK_TOO_LARGE}",
                REASON_BLOCK_TOO_LARGE,
            )
        return RepairPlan(
            target=TARGET_SCRIPT,
            reason="behavior_failed",
            allowed_scope=ALLOWED_SCOPE[TARGET_SCRIPT],
            failed_assertion_ids=failed_ids,
            selectors=selectors,
            failed_evidence=evidence,
            parent_block=location.content,
            block_index=location.index,
            block_id=location.block_id,
            content_start=location.content_start,
            content_end=location.content_end,
        )

    if _GEOMETRY_PRIMITIVE in primitives:
        location, block_reason = locate_block(
            html, TARGET_STYLE, selectors=selectors
        )
        if location is None:
            return page(f"style_unavailable:{block_reason}", block_reason)
        if len(location.content) > _MAX_DIRECTED_BLOCK_CHARS:
            return page(
                f"style_unavailable:{REASON_BLOCK_TOO_LARGE}",
                REASON_BLOCK_TOO_LARGE,
            )
        return RepairPlan(
            target=TARGET_STYLE,
            reason="geometry_failed",
            allowed_scope=ALLOWED_SCOPE[TARGET_STYLE],
            failed_assertion_ids=failed_ids,
            selectors=selectors,
            failed_evidence=evidence,
            parent_block=location.content,
            block_index=location.index,
            block_id=location.block_id,
            content_start=location.content_start,
            content_end=location.content_end,
        )

    section, section_reason = _find_section(html, selectors)
    if section is not None:
        if len(section.inner) > _MAX_DIRECTED_BLOCK_CHARS:
            return page(
                f"section_unavailable:{REASON_BLOCK_TOO_LARGE}",
                REASON_BLOCK_TOO_LARGE,
            )
        sections = artifact_patching.parse_marked_sections(html)
        section_index = next(
            (index for index, item in enumerate(sections) if item.key == section.key),
            0,
        )
        return RepairPlan(
            target=TARGET_SECTION,
            reason="section_failed",
            allowed_scope=ALLOWED_SCOPE[TARGET_SECTION],
            failed_assertion_ids=failed_ids,
            selectors=selectors,
            section_key=section.key,
            failed_evidence=evidence,
            parent_block=section.inner,
            block_index=section_index,
        )
    return page(f"section_unavailable:{section_reason}", section_reason)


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


def _validate_section_content(content: str) -> None:
    lowered = content.lower()
    if any(marker in lowered for marker in _SECTION_FORBIDDEN):
        raise RepairPatchError(REASON_PATCH_BREAKOUT)


def parse_patch(
    raw: Any,
    expected_target: str,
    plan: Optional[RepairPlan] = None,
) -> AcceptanceRepairPatch:
    """解析模型补丁：校验 JSON、目标/范围、长度与闭合标签逃逸。"""
    payload = _loads_patch_payload(raw)
    try:
        patch = AcceptanceRepairPatch.model_validate(payload)
    except ValidationError as exc:
        raise RepairPatchError(REASON_PATCH_INVALID) from exc
    if patch.target != expected_target:
        raise RepairPatchError("patch_target_mismatch")
    if len(patch.content) > _MAX_PATCH_CHARS:
        raise RepairPatchError("patch_too_large")
    if not patch.content.strip():
        raise RepairPatchError(REASON_PATCH_INVALID)
    if patch.target == TARGET_SECTION:
        if plan is None or not plan.section_key:
            raise RepairPatchError(REASON_SECTION_KEY_MISMATCH)
        if patch.section_key != plan.section_key:
            raise RepairPatchError(REASON_SECTION_KEY_MISMATCH)
        _validate_section_content(patch.content)
    else:
        lowered = patch.content.lower()
        if "</style>" in lowered or "</script>" in lowered:
            raise RepairPatchError(REASON_PATCH_BREAKOUT)
    return patch


def _replace_section_inner(block: str, content: str) -> str:
    opening = _OPEN_SECTION_MARKER_RE.match(block)
    closing = _CLOSE_SECTION_MARKER_RE.search(block)
    if opening is None or closing is None:
        raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED)
    return f"{opening.group(0)}{content}{closing.group(0)}"


def _apply_section_patch(
    html: str, patch: AcceptanceRepairPatch, plan: Optional[RepairPlan]
) -> str:
    if plan is None or not plan.section_key:
        raise RepairApplyError(REASON_SECTION_KEY_MISMATCH)
    if patch.section_key != plan.section_key:
        raise RepairApplyError(REASON_SECTION_KEY_MISMATCH)
    try:
        _validate_section_content(patch.content)
    except RepairPatchError as exc:
        raise RepairApplyError(str(exc)) from exc
    try:
        sections = artifact_patching.parse_marked_sections(html)
    except artifact_patching.SectionMarkerError as exc:
        raise RepairApplyError(REASON_SECTION_MARKERS_MISSING) from exc
    section = next((item for item in sections if item.key == plan.section_key), None)
    if section is None:
        raise RepairApplyError(REASON_SECTION_NOT_FOUND)
    if artifact_patching.normalize_html(patch.content) == artifact_patching.normalize_html(
        section.inner
    ):
        raise RepairApplyError(REASON_SECTION_UNCHANGED)
    fragment = _replace_section_inner(section.block, patch.content)
    try:
        result = artifact_patching.apply_section_patch(
            html,
            {section.key: fragment},
            [{"op": "update", "key": section.key}],
        )
    except (
        artifact_patching.SectionMarkerError,
        artifact_patching.SectionPatchError,
    ) as exc:
        raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED) from exc
    except ValueError as exc:
        raise RepairApplyError(REASON_STRUCTURE_INVALID) from exc
    try:
        after = artifact_patching.parse_marked_sections(result)
    except artifact_patching.SectionMarkerError as exc:
        raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED) from exc
    if [item.key for item in after] != [item.key for item in sections]:
        raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED)
    target_after = next((item for item in after if item.key == section.key), None)
    if target_after is None or artifact_patching.normalize_html(
        target_after.inner
    ) != artifact_patching.normalize_html(patch.content):
        raise RepairApplyError(REASON_SECTION_STRUCTURE_CHANGED)
    return result


def apply_patch(
    html: str,
    patch: AcceptanceRepairPatch,
    plan: Optional[RepairPlan] = None,
) -> str:
    """把补丁应用到目标块，并做结构与标记校验。"""
    if patch.target == TARGET_SECTION:
        return _apply_section_patch(html, patch, plan)

    location: Optional[BlockLocation] = None
    if (
        plan is not None
        and plan.target == patch.target
        and plan.content_start is not None
        and plan.content_end is not None
    ):
        start, end = plan.content_start, plan.content_end
        if (
            0 <= start <= end <= len(html)
            and html[start:end] == plan.parent_block
        ):
            location = BlockLocation(
                target=patch.target,
                content=plan.parent_block,
                content_start=start,
                content_end=end,
                index=plan.block_index or 0,
                block_id=plan.block_id,
            )
        else:
            raise RepairApplyError(REASON_BLOCK_CHANGED)
    else:
        location, block_reason = locate_block(
            html,
            patch.target,
            selectors=plan.selectors if plan is not None else (),
        )
        if location is None:
            raise RepairApplyError(block_reason or REASON_BLOCK_MISSING)
        if plan is not None and plan.block_index is not None:
            if location.index != plan.block_index:
                raise RepairApplyError(REASON_BLOCK_CHANGED)
        if plan is not None and plan.block_id and location.block_id != plan.block_id:
            raise RepairApplyError(REASON_BLOCK_CHANGED)

    if patch.content.strip() == (location.content or "").strip():
        raise RepairApplyError(REASON_PATCH_UNCHANGED)
    result = (
        html[: location.content_start]
        + patch.content
        + html[location.content_end :]
    )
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
