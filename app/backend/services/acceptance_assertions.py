"""Phase 19：断言推导、白名单校验与差分判定。

推导顺序：确定性规则优先；规则不足时可由模型补全，但模型输出必须
通过 Pydantic 闭集 schema、来源可追溯与最多 5 条的限制。本模块不调用
任何真实模型，也不访问浏览器。
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, List, Optional, Sequence

from pydantic import ValidationError

from models.studio_iterations import loads_json
from schemas.acceptance import (
    PRIMITIVES,
    AcceptanceAction,
    AcceptanceAssertion,
    AcceptanceCheck,
    AcceptanceExpectation,
)
from services import artifact_contract, feature_contract

MAX_ASSERTIONS = 5
DEFAULT_TILES = 2
DEFAULT_SCORE = 0

_NORMALIZE_RE = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_SCORE_TARGET_RE = re.compile(r"(?:分数|得分|score)[^\d]{0,16}(\d{1,6})", re.IGNORECASE)

_STYLE_WORDS = (
    "颜色", "配色", "字体", "字号", "圆角", "边距", "间距", "阴影", "背景", "主题",
    "文案", "样式", "红色", "蓝色", "绿色", "黑色", "白色", "灰色", "紫色", "橙色",
    "css", "style", "color", "font", "padding", "margin", "shadow",
)
_BEHAVIOR_WORDS = (
    "按钮", "点击", "移动", "方向", "分数", "计分", "得分", "重开", "重新开始",
    "刷新", "持久化", "localstorage", "棋盘", "棋子", "方块", "拖拽", "输入",
    "计算", "score", "click", "move", "restart", "逻辑", "行为",
)

_SELECTOR_SCORE = "#score"
_SELECTOR_TILES = ".tile"
_SELECTOR_BOARD = ".board"
_SELECTOR_RESTART = "#restart"


def normalize_text(value: Any) -> str:
    """去掉标点/空白并小写，用于来源引用与签名比较。"""
    return _NORMALIZE_RE.sub("", str(value or "").lower())


def source_text(
    *,
    requirement: str = "",
    revision_note: str = "",
    parent_version: Any = None,
    outline: Optional[dict] = None,
) -> str:
    """可追溯来源：用户本轮原话 + 父版本功能快照/Outline 文案。"""
    parts = [requirement or "", revision_note or ""]
    parts.extend(_parent_labels(parent_version))
    parts.extend(_outline_labels(outline))
    parent_outline = loads_json(getattr(parent_version, "outline_json", None))
    if isinstance(parent_outline, dict):
        parts.append(str(parent_outline.get("title") or ""))
        for section in parent_outline.get("sections") or []:
            if isinstance(section, dict):
                parts.append(str(section.get("name") or ""))
                parts.extend(str(item) for item in section.get("blocks") or [] if item)
        parts.extend(str(item) for item in parent_outline.get("interactions") or [] if item)
        parts.extend(str(item) for item in parent_outline.get("features") or [] if item)
    return "\n".join(part for part in parts if part)


def _outline_labels(outline: Optional[dict]) -> List[str]:
    if not isinstance(outline, dict):
        return []
    labels: List[str] = []
    if outline.get("title"):
        labels.append(str(outline["title"]))
    for section in outline.get("sections") or []:
        if isinstance(section, dict):
            if section.get("name"):
                labels.append(str(section["name"]))
            labels.extend(str(item) for item in section.get("blocks") or [] if item)
    labels.extend(str(item) for item in outline.get("features") or [] if item)
    labels.extend(str(item) for item in outline.get("interactions") or [] if item)
    return labels


def _parent_labels(parent_version: Any) -> List[str]:
    if parent_version is None:
        return []
    snapshot = feature_contract.snapshot_from_version(parent_version)
    labels = feature_contract.feature_labels(snapshot)
    outline = loads_json(getattr(parent_version, "outline_json", None))
    if isinstance(outline, dict):
        for section in outline.get("sections") or []:
            if isinstance(section, dict) and section.get("name"):
                labels.append(str(section["name"]))
        for item in outline.get("features") or []:
            if isinstance(item, str) and item.strip():
                labels.append(item.strip())
        for item in outline.get("interactions") or []:
            if isinstance(item, str) and item.strip():
                labels.append(item.strip())
    seen = set()
    result = []
    for label in labels:
        if label and label not in seen:
            seen.add(label)
            result.append(label)
    return result


def _profile(parent_version: Any, outline: Optional[dict] = None) -> dict:
    """识别可确定性断言的页面能力；只认常见 2048 语义关键词。"""
    labels = _parent_labels(parent_version) + _outline_labels(outline)
    labels = list(dict.fromkeys(labels))
    joined = "\n".join(labels).lower()

    def has(*needles: str) -> bool:
        return any(needle.lower() in joined for needle in needles)

    return {
        "score": has("分数", "得分", "score"),
        "tiles": has("棋子", "方块", "tile"),
        "board": has("棋盘", "board"),
        "restart": has("重新开始", "重开", "restart"),
        "move": has("方向键", "移动", "箭头", "move"),
        "persist": has("localstorage", "持久化", "刷新后"),
        "labels": labels,
    }


def _first_label(labels: Sequence[str], *needles: str, fallback: str = "") -> str:
    for label in labels:
        if any(needle.lower() in label.lower() for needle in needles):
            return label
    return fallback


def _quote_source(*, requirement: str, revision_note: str, parent_version: Any, fallback: str) -> str:
    """优先用本轮用户原话；没有时退回父功能文案，并保证非空。"""
    for candidate in (revision_note, requirement):
        if candidate and candidate.strip():
            return candidate.strip()[:200]
    return (fallback or "父版本功能清单")[:200]


def _count_check(selector: str, equals: int) -> AcceptanceCheck:
    return AcceptanceCheck(kind="count", selector=selector, equals=equals)


def _number_check(selector: str, equals: float, tolerance: float = 0) -> AcceptanceCheck:
    return AcceptanceCheck(kind="number", selector=selector, equals=equals, tolerance=tolerance)


def _geometry_check(selector: str, container: str) -> AcceptanceCheck:
    return AcceptanceCheck(kind="geometry", selector=selector, container=container, relation="inside")


def _assertion(
    *,
    assertion_id: str,
    source_quote: str,
    primitive: str,
    target: str,
    checks: List[AcceptanceCheck],
    steps: Optional[List[AcceptanceAction]] = None,
    reload: bool = False,
) -> AcceptanceAssertion:
    return AcceptanceAssertion(
        id=assertion_id,
        source_quote=source_quote,
        primitive=primitive,
        target=target,
        expectation=AcceptanceExpectation(steps=steps or [], reload=reload, checks=checks),
    )


def score_target(text: str) -> Optional[int]:
    """从用户原话中提取“分数/得分改成 N”的目标值。"""
    match = _SCORE_TARGET_RE.search(text or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except ValueError:
        return None


def is_style_only(text: str) -> bool:
    """纯样式/文案变更：出现样式词且没有任何行为词。"""
    lowered = (text or "").lower()
    has_style = any(word in lowered for word in _STYLE_WORDS)
    has_behavior = any(word in lowered for word in _BEHAVIOR_WORDS)
    return has_style and not has_behavior


def selector_preflight_assertions(contract: Any) -> List[AcceptanceAssertion]:
    """契约声明的必需选择器必须先存在；缺失直接失败，不降级为 not_applicable。"""
    parsed = artifact_contract.contract_from_payload(contract)
    if parsed is None:
        return []
    assertions: List[AcceptanceAssertion] = []
    seen: set[str] = set()
    for selector in parsed.selectors:
        if not selector.required:
            continue
        assertion_id = ("selector_" + acceptance_assertions_sanitize(selector.id))[:32]
        if assertion_id in seen:
            continue
        seen.add(assertion_id)
        assertions.append(
            AcceptanceAssertion(
                id=assertion_id,
                source_quote=f"契约选择器 {selector.id} 必须存在"[:200],
                primitive="count",
                target=selector.selector,
                expectation=AcceptanceExpectation(
                    checks=[
                        AcceptanceCheck(
                            kind="count", selector=selector.selector, minimum=1
                        )
                    ]
                ),
            )
        )
    return assertions


def acceptance_assertions_sanitize(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "_-" else "_" for char in value.lower())
    return cleaned.strip("_") or "selector"


def derive_assertions(
    *,
    requirement: str = "",
    revision_note: str = "",
    parent_version: Any = None,
    outline: Optional[dict] = None,
    contract: Any = None,
) -> List[AcceptanceAssertion]:
    """确定性推导 1–5 条断言；有契约时优先按契约生成。"""
    parsed_contract = artifact_contract.contract_from_payload(contract)
    if parsed_contract is None:
        parsed_contract = artifact_contract.contract_from_outline(outline)
    if parsed_contract is not None:
        contract_assertions = artifact_contract.assertions_from_contract(parsed_contract)
        if contract_assertions:
            return contract_assertions[:MAX_ASSERTIONS]
    combined = f"{requirement}\n{revision_note}"
    profile = _profile(parent_version, outline=outline)
    if not any(profile[key] for key in ("score", "tiles", "board", "restart", "move")):
        return []

    target_score = score_target(combined)
    if target_score is None and is_style_only(combined):
        return []

    expected_score = target_score if target_score is not None else DEFAULT_SCORE
    labels = profile["labels"]
    quote = _quote_source(
        requirement=requirement,
        revision_note=revision_note,
        parent_version=parent_version,
        fallback=_first_label(labels, "分数", "棋子", "棋盘"),
    )
    assertions: List[AcceptanceAssertion] = []

    if profile["tiles"]:
        assertions.append(
            _assertion(
                assertion_id="tiles_initial",
                source_quote=quote,
                primitive="initial_state",
                target=_SELECTOR_TILES,
                checks=[_count_check(_SELECTOR_TILES, DEFAULT_TILES)],
            )
        )
    if profile["score"]:
        assertions.append(
            _assertion(
                assertion_id="score_initial",
                source_quote=quote,
                primitive="initial_state",
                target=_SELECTOR_SCORE,
                checks=[_number_check(_SELECTOR_SCORE, expected_score)],
            )
        )
    if target_score is not None and profile["score"]:
        note = (revision_note or requirement or quote).strip()[:200]
        assertions.append(
            _assertion(
                assertion_id="score_expected",
                source_quote=note,
                primitive="text_value",
                target=_SELECTOR_SCORE,
                checks=[_number_check(_SELECTOR_SCORE, target_score)],
            )
        )
    if profile["board"] and profile["move"]:
        assertions.append(
            _assertion(
                assertion_id="tiles_move_within_board",
                source_quote=quote,
                primitive="post_interaction",
                target=_SELECTOR_TILES,
                steps=[
                    AcceptanceAction(type="key", key="ArrowLeft"),
                    AcceptanceAction(type="wait", millis=120),
                    AcceptanceAction(type="key", key="ArrowUp"),
                    AcceptanceAction(type="wait", millis=120),
                    AcceptanceAction(type="key", key="ArrowRight"),
                    AcceptanceAction(type="wait", millis=120),
                    AcceptanceAction(type="key", key="ArrowDown"),
                    AcceptanceAction(type="wait", millis=120),
                ],
                checks=[
                    AcceptanceCheck(kind="count", selector=_SELECTOR_TILES, minimum=1),
                    _geometry_check(_SELECTOR_TILES, _SELECTOR_BOARD),
                ],
            )
        )
    if profile["restart"]:
        checks = [_count_check(_SELECTOR_TILES, DEFAULT_TILES)] if profile["tiles"] else []
        if profile["score"]:
            checks.append(_number_check(_SELECTOR_SCORE, expected_score))
        if checks:
            assertions.append(
                _assertion(
                    assertion_id="restart_resets",
                    source_quote=quote,
                    primitive="post_interaction",
                    target=_SELECTOR_RESTART,
                    steps=[
                        AcceptanceAction(type="click", selector=_SELECTOR_RESTART),
                        AcceptanceAction(type="wait", millis=120),
                    ],
                    checks=checks,
                )
            )
    return assertions[:MAX_ASSERTIONS]


def _canonical(value: Any) -> Any:
    """把 JSON 往返产生的 0.0 与 0 归一，避免同一断言签名不一致。"""
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def assertion_signature(assertion: AcceptanceAssertion) -> str:
    """忽略 id/来源/归类的行为签名，用于判定回归或新增。"""
    payload = assertion.model_dump(exclude={"id", "source_quote", "origin"})
    return json.dumps(_canonical(payload), ensure_ascii=False, sort_keys=True)


def merge_assertions(
    primary: Iterable[AcceptanceAssertion],
    secondary: Iterable[AcceptanceAssertion] = (),
    *,
    limit: int = MAX_ASSERTIONS,
) -> List[AcceptanceAssertion]:
    """合并断言并按签名去重；先到先得，最多 limit 条。"""
    merged: List[AcceptanceAssertion] = []
    seen = set()
    for assertion in list(primary) + list(secondary):
        signature = assertion_signature(assertion)
        if signature in seen:
            continue
        seen.add(signature)
        merged.append(assertion)
        if len(merged) >= limit:
            break
    return merged


def normalize_model_assertions(
    raw: Any,
    *,
    requirement: str = "",
    revision_note: str = "",
    parent_version: Any = None,
    outline: Optional[dict] = None,
    limit: int = MAX_ASSERTIONS,
    strict_limit: bool = False,
) -> List[AcceptanceAssertion]:
    """校验模型补全：闭集原语、未知字段拒绝、来源可追溯、最多 5 条。

    ``strict_limit=True`` 时，模型一次给出超过 ``limit`` 条即整体作废，
    由调用方回退确定性规则，而不是静默截断。
    """
    if not isinstance(raw, list):
        return []
    if strict_limit and len(raw) > limit:
        return []
    traceable_source = source_text(
        requirement=requirement,
        revision_note=revision_note,
        parent_version=parent_version,
        outline=outline,
    )
    normalized: List[AcceptanceAssertion] = []
    seen_ids = set()
    seen_signatures = set()
    for item in raw:
        if isinstance(item, AcceptanceAssertion):
            candidate = item
        else:
            try:
                candidate = AcceptanceAssertion.model_validate(item)
            except (ValidationError, TypeError):
                continue
        if candidate.id in seen_ids:
            continue
        if candidate.primitive not in PRIMITIVES:
            continue
        quote = normalize_text(candidate.source_quote)
        if len(quote) < 2 or quote not in normalize_text(traceable_source):
            continue
        signature = assertion_signature(candidate)
        if signature in seen_signatures:
            continue
        seen_ids.add(candidate.id)
        seen_signatures.add(signature)
        normalized.append(candidate)
        if len(normalized) >= limit:
            break
    return normalized


def _supersede_key(assertion: AcceptanceAssertion) -> tuple:
    """同一原语 + 目标 + 判定类型视为同一行为的改写，新旧不同时以本轮为准。"""
    return (
        assertion.primitive,
        assertion.target,
        tuple(sorted(check.kind for check in assertion.expectation.checks)),
    )


def classify_assertions_with_superseded(
    derived: Sequence[AcceptanceAssertion],
    parent_accepted: Sequence[AcceptanceAssertion],
) -> tuple[List[AcceptanceAssertion], List[AcceptanceAssertion], List[AcceptanceAssertion]]:
    """把本轮断言分成新增、回归与被取代三组。

    同一原语、同一目标、同一判定类型但期望值变化的父断言视为“被取代”：
    它不再是回归集，也不会被静默删除；调用方必须把被取代项写入审计。
    """
    parent_signatures = {assertion_signature(item) for item in parent_accepted}
    fresh: List[AcceptanceAssertion] = []
    regression: List[AcceptanceAssertion] = []
    for assertion in derived:
        if assertion_signature(assertion) in parent_signatures:
            regression.append(assertion.model_copy(update={"origin": "regression"}))
        else:
            fresh.append(assertion.model_copy(update={"origin": "new"}))
    derived_signatures = {assertion_signature(item) for item in derived}
    derived_keys = {_supersede_key(item) for item in derived}
    superseded: List[AcceptanceAssertion] = []
    for assertion in parent_accepted:
        signature = assertion_signature(assertion)
        if signature in derived_signatures:
            continue
        if _supersede_key(assertion) in derived_keys:
            superseded.append(assertion.model_copy(update={"origin": "regression"}))
            continue
        regression.append(assertion.model_copy(update={"origin": "regression"}))
    # 回归集不受“新增断言最多 5 条”限制；父版本已验收的断言全部重跑。
    return fresh, merge_assertions(regression, limit=MAX_ASSERTIONS * 4), superseded


def classify_assertions(
    derived: Sequence[AcceptanceAssertion],
    parent_accepted: Sequence[AcceptanceAssertion],
) -> tuple[List[AcceptanceAssertion], List[AcceptanceAssertion]]:
    """兼容旧调用：只返回新增与回归，被取代项由审计入口单独读取。"""
    fresh, regression, _ = classify_assertions_with_superseded(derived, parent_accepted)
    return fresh, regression


def differential_verdict(
    *, parent_passed: Optional[bool], child_passed: bool
) -> tuple[bool, Optional[str]]:
    """差分判定：新增断言必须父失败、子通过。"""
    if not child_passed:
        return False, "child_failed"
    if parent_passed is True:
        return False, "no_differentiation"
    if parent_passed is False:
        return True, None
    return False, "parent_unverified"
