"""产物契约的领域规则：识别应用类型、套领域模板、校验与推导断言。

本模块是确定性纯函数集合，不调用模型、不访问数据库。契约随变更单/版本
存放在现有 JSON 字段中：计划写入 ``plan.contract``，页面结构与版本写入
``outline.contract``；历史版本没有该字段时由读取方标记 ``missing``。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from pydantic import ValidationError

from models.studio_iterations import loads_json
from schemas.acceptance import AcceptanceAction, AcceptanceAssertion, AcceptanceCheck, AcceptanceExpectation
from schemas.artifact_contract import (
    ArtifactContract,
    ContractApp,
    ContractComponent,
    ContractEvent,
    ContractFeature,
    ContractInvariant,
    ContractPatch,
    ContractProvenance,
    ContractSelector,
    ContractStorageKey,
    DisplaySample,
    InitialStateEntry,
)

GAME_2048 = "game.2048"
CONTRACT_STATUS_STORED = "stored"
CONTRACT_STATUS_MISSING = "missing"

_CN_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_COUNT_TOKEN = r"[0-9一二两三四五六七八九十]+"
_COUNT_UNIT = r"(?:枚|个|块|颗|粒)"
_CHANGE_NUM_RE = re.compile(
    rf"(?:从\s*)?({_COUNT_TOKEN})\s*{_COUNT_UNIT}?\s*(?:改|改到|改成|改为|调整成|调整为|变成|变为)\s*({_COUNT_TOKEN})"
)
_OPEN_COUNT_RE = re.compile(
    rf"(?:开局|初始|起始|一开始|启动时)[^0-9一二两三四五六七八九十]{{0,12}}({_COUNT_TOKEN})\s*{_COUNT_UNIT}"
)
_RESTART_COUNT_RE = re.compile(
    rf"(?:重开|重新开始|重置)[^0-9一二两三四五六七八九十]{{0,12}}({_COUNT_TOKEN})\s*{_COUNT_UNIT}"
)
_TILE_CHANGE_RE = re.compile(
    rf"(?:棋子|方块|数字块|tiles?)[^0-9一二两三四五六七八九十]{{0,12}}"
    rf"(?:改成|改为|设为|调整为|变成|变为)\s*({_COUNT_TOKEN})"
)
_BOARD_RE = re.compile(r"(\d+)\s*[x×*]\s*(\d+)")
_SCORE_RE = re.compile(
    r"(?<!最高)(?:初始|开局|起始|当前)?\s*(?:分数|得分|score)"
    r"(?:显示|展示|值)?\s*(?:必须|应该|要)?\s*"
    r"(?:为|是|改成|改为|设为|=|:|：)?\s*(\d+)",
    re.IGNORECASE,
)
_SCORE_SHORT_RE = re.compile(
    r"(?:初始|开局|起始)\s*分\s*(?:必须|应该|要|为|是|改成|改为|设为|=|:|：)?\s*(\d+)"
)
_SCORE_TARGET_RE = re.compile(
    r"(?<!最高)(?:当前)?\s*(?:分数|得分)(?:显示|展示)?\s*"
    r"(?:改成|改为|设为|显示为|调整为)\s*(\d+)"
)


class ContractValidationError(ValueError):
    """契约字段不合法；路由映射为 422。"""


class ContractConflictError(ValueError):
    """页面结构回填的核心值与计划契约冲突；路由映射为 409。"""

    def __init__(self, conflicts: Sequence[Dict[str, Any]]):
        self.conflicts = list(conflicts)
        super().__init__("契约核心字段冲突")


class ContractIncompleteError(ValueError):
    """核心字段缺失且领域模板无法安全补全；路由映射为 409。"""

    def __init__(self, missing: Sequence[str]):
        self.missing = list(missing)
        super().__init__("契约核心字段缺失")


class ContractPatchError(ValueError):
    """手动编辑契约 patch 非法；路由映射为 422，并给出明确错误码与原因。"""

    def __init__(self, reason: str, details: Optional[Dict[str, Any]] = None):
        self.reason = reason
        self.details = dict(details or {})
        super().__init__(reason)


#: 契约 patch 的键字段：选择器/组件用 id，初始值与展示样例用 key。
_PATCH_KEY_FIELDS = {
    "selectors": "id",
    "initial_state": "key",
    "display_samples": "key",
    "components": "id",
}


def detect_app_type(text: str) -> str:
    """只识别少量明确类型；无法识别时返回 generic，不猜领域默认。"""
    lowered = (text or "").lower()
    if "2048" in lowered:
        return GAME_2048
    return "generic"


def _to_int(token: str) -> Optional[int]:
    token = (token or "").strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token == "十":
        return 10
    if "十" in token:
        left, _, right = token.partition("十")
        tens = _CN_DIGITS.get(left, 1) if left else 1
        ones = _CN_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return _CN_DIGITS.get(token)


def _first_count(pattern: re.Pattern[str], text: str) -> Optional[int]:
    match = pattern.search(text or "")
    if not match:
        return None
    token = match.group(2) if match.lastindex and match.lastindex >= 2 else match.group(1)
    return _to_int(token)


def _explicit_count(text: str) -> Tuple[Optional[int], bool]:
    """返回（棋子数，是否用户明确）。优先识别“从 2 改成 4”这类变更。"""
    match = _CHANGE_NUM_RE.search(text or "")
    if match:
        value = _to_int(match.group(2))
        if value is not None:
            return value, True
    for pattern in (_OPEN_COUNT_RE, _RESTART_COUNT_RE, _TILE_CHANGE_RE):
        value = _first_count(pattern, text or "")
        if value is not None:
            return value, True
    return None, False


def _explicit_score(text: str) -> Tuple[Optional[int], bool]:
    for pattern in (_SCORE_RE, _SCORE_SHORT_RE):
        match = pattern.search(text or "")
        if not match:
            continue
        try:
            return int(match.group(1)), True
        except (TypeError, ValueError):
            continue
    return None, False


def _board_size(text: str, parent: Optional[ArtifactContract]) -> Tuple[int, int, bool]:
    match = _BOARD_RE.search(text or "")
    if match:
        rows, cols = int(match.group(1)), int(match.group(2))
        if rows > 0 and cols > 0:
            return rows, cols, True
    if parent is not None:
        rows = int(parent.state_value("board.rows", 4) or 4)
        cols = int(parent.state_value("board.cols", 4) or 4)
        return rows, cols, False
    return 4, 4, False


def _contract_id(requirement: str, revision_note: str, base_version_id: Optional[int]) -> str:
    raw = f"{requirement}\n{revision_note}\n{base_version_id or 0}"
    return "contract-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _requirement_digest(requirement: str, revision_note: str) -> str:
    return "sha256:" + hashlib.sha256(
        f"{requirement}\n{revision_note}".encode("utf-8")
    ).hexdigest()


def _evidence_count(requirement: str, value: int, *, restart: bool = False) -> str:
    text = requirement or ""
    for pattern in (
        _CHANGE_NUM_RE,
        _RESTART_COUNT_RE if restart else _OPEN_COUNT_RE,
        _TILE_CHANGE_RE,
    ):
        match = pattern.search(text)
        if match:
            return match.group(0).strip()[:240]
    return f"开局 {value} 枚棋子"


def _evidence_score(requirement: str, value: int) -> str:
    for pattern in (_SCORE_RE, _SCORE_SHORT_RE):
        match = pattern.search(requirement or "")
        if match:
            return match.group(0).strip()[:240]
    return f"初始 {value} 分"


def _target_score(text: str) -> Optional[int]:
    match = _SCORE_TARGET_RE.search(text or "")
    if not match:
        return None
    try:
        return int(match.group(1))
    except (TypeError, ValueError):
        return None


def _build_2048(
    requirement: str,
    *,
    revision_note: str,
    base_version_id: Optional[int],
    parent: Optional[ArtifactContract],
) -> ArtifactContract:
    text = f"{requirement}\n{revision_note}".strip()
    count, count_explicit = _explicit_count(text)
    if count is None:
        count = int(parent.state_value("tiles.count", 2)) if parent else 2
        count_source = parent.state_entry("tiles.count").source if parent and parent.state_entry("tiles.count") else "domain_default"
    else:
        count_source = "user_explicit"

    score, score_explicit = _explicit_score(text)
    if score is None:
        score = int(parent.state_value("score", 0)) if parent else 0
        score_source = parent.state_entry("score").source if parent and parent.state_entry("score") else "domain_default"
    else:
        score_source = "user_explicit"

    rows, cols, board_explicit = _board_size(text, parent)
    board_source = "user_explicit" if board_explicit else (
        parent.state_entry("board.rows").source if parent and parent.state_entry("board.rows") else "domain_default"
    )
    count_evidence = _evidence_count(requirement, count, restart=True)
    score_evidence = _evidence_score(requirement, score)

    app_source = (
        "user_explicit"
        if "2048" in text.lower()
        or (parent is not None and parent.app.source == "user_explicit")
        else "model_inferred"
    )
    contract = ArtifactContract(
        contract_id=_contract_id(requirement, revision_note, base_version_id),
        base_version_id=base_version_id,
        app=ContractApp(
            type=GAME_2048,
            label="2048",
            runtime_kind="interactive",
            source=app_source,  # type: ignore[arg-type]
            confidence="high" if app_source == "user_explicit" else "medium",
        ),
        invariants=[
            ContractInvariant(
                id="inv.board.size",
                statement=f"棋盘固定为 {rows}×{cols}，共 {rows * cols} 格",
                kind="grid",
                component_id="board",
                selector_id="sel.cell",
                params={"rows": rows, "cols": cols, "assertion_id": "board_cells"},
                source=board_source,  # type: ignore[arg-type]
                evidence=f"{rows}×{cols}" if board_explicit else "template:game.2048",
            ),
            ContractInvariant(
                id="inv.tiles.initial",
                statement=f"新开局只有 {count} 枚棋子",
                source=count_source,  # type: ignore[arg-type]
                evidence=count_evidence,
            ),
            ContractInvariant(
                id="inv.score.initial",
                statement=f"新开局分数为 {score}",
                source=score_source,  # type: ignore[arg-type]
                evidence=score_evidence,
            ),
            ContractInvariant(
                id="inv.restart",
                statement=f"重开后回到 {count} 枚棋子、{score} 分",
                source=count_source,  # type: ignore[arg-type]
                evidence=count_evidence,
            ),
            ContractInvariant(
                id="inv.spawn.values",
                statement="新棋子从 2 或 4 中随机",
                source="domain_default",
                evidence="template:game.2048",
            ),
        ],
        initial_state=[
            InitialStateEntry(
                key="board.rows",
                value=rows,
                value_type="int",
                apply_on="launch_and_restart",
                source=board_source,  # type: ignore[arg-type]
                evidence=f"{rows}×{cols}" if board_explicit else "template:game.2048",
                required=True,
            ),
            InitialStateEntry(
                key="board.cols",
                value=cols,
                value_type="int",
                apply_on="launch_and_restart",
                source=board_source,  # type: ignore[arg-type]
                evidence=f"{rows}×{cols}" if board_explicit else "template:game.2048",
                required=True,
            ),
            InitialStateEntry(
                key="score",
                value=score,
                value_type="int",
                apply_on="launch_and_restart",
                source=score_source,  # type: ignore[arg-type]
                evidence=score_evidence,
                required=True,
                component_id="score",
                selector_id="sel.score",
                assertion="value",
                assertion_id="score_initial",
            ),
            InitialStateEntry(
                key="tiles.count",
                value=count,
                value_type="int",
                apply_on="launch_and_restart",
                source=count_source,  # type: ignore[arg-type]
                evidence=count_evidence,
                required=True,
                component_id="board",
                selector_id="sel.tile",
                assertion="count",
                assertion_id="tiles_initial",
            ),
            InitialStateEntry(
                key="tiles.spawn_values",
                value=[2, 4],
                value_type="list",
                apply_on="launch_and_restart",
                source="domain_default",
                evidence="template:game.2048",
                required=True,
            ),
        ],
        display_samples=[
            DisplaySample(
                key="sample.score",
                label="当前分数展示样例",
                value=128,
                runtime=False,
                render="placeholder",
                shown_in="score",
                source="model_inferred",
                note="只作占位，运行时必须使用 initial_state.score",
            ),
            DisplaySample(
                key="sample.best_score",
                label="最高分展示样例",
                value=2048,
                runtime=False,
                render="placeholder",
                shown_in="best_score",
                source="model_inferred",
                note="只作占位，运行时从存储读取，缺失时为 0",
            ),
            DisplaySample(
                key="sample.board_tiles",
                label="棋盘展示样例",
                value=6,
                runtime=False,
                render="demo_panel",
                shown_in="board",
                source="model_inferred",
                note="只用于演示面板，不得作为开局棋子数",
            ),
            DisplaySample(
                key="sample.restart_tiles",
                label="重开展示样例",
                value=4,
                runtime=False,
                render="placeholder",
                shown_in="restart",
                source="model_inferred",
                note="只作说明，重开后仍为 initial_state.tiles.count",
            ),
        ],
        components=[
            ContractComponent(id="board", name="棋盘", role="board", source="user_explicit"),
            ContractComponent(id="score", name="当前分数", role="score", source="user_explicit"),
            ContractComponent(id="best_score", name="最高分", role="score", source="user_explicit"),
            ContractComponent(id="restart", name="重新开始", role="control", source="user_explicit"),
            ContractComponent(id="status", name="状态提示", role="status", source="domain_default"),
            ContractComponent(id="game_over", name="游戏结束弹层", role="dialog", source="domain_default"),
        ],
        selectors=[
            ContractSelector(id="sel.board", component_id="board", selector=".board", source="model_inferred"),
            ContractSelector(id="sel.cell", component_id="board", selector=".board .cell", source="model_inferred"),
            ContractSelector(id="sel.tile", component_id="board", selector=".tile", source="model_inferred"),
            ContractSelector(id="sel.score", component_id="score", selector="#score", source="model_inferred"),
            ContractSelector(id="sel.best", component_id="best_score", selector="#best-score", source="model_inferred"),
            ContractSelector(id="sel.restart", component_id="restart", selector="#restart", source="model_inferred"),
        ],
        features=[
            ContractFeature(id="f.move", statement="方向键或按钮移动棋子", source="user_explicit", acceptance_ids=["tiles_move_within_board"]),
            ContractFeature(id="f.merge", statement="相同数值相邻合并并加分", source="domain_default"),
            ContractFeature(id="f.spawn", statement="每次有效移动后生成一个新棋子", source="domain_default"),
            ContractFeature(id="f.restart", statement="重开后回到初始状态", source="user_explicit", acceptance_ids=["restart_resets"]),
            ContractFeature(id="f.best_score", statement="最高分保存并在刷新后保留", source="user_explicit"),
        ],
        storage_keys=[
            ContractStorageKey(
                key="atoms.2048.best",
                purpose="保存历史最高分",
                scope="local",
                on_missing="zero",
                source="user_explicit",
            )
        ],
        events=[
            ContractEvent(
                id="ev.move",
                kind="move",
                trigger="keydown:ArrowUp|ArrowDown|ArrowLeft|ArrowRight",
                target="board",
                handler="按行列移动并合并同值棋子",
                params={
                    "selector_id": "sel.tile",
                    "container_selector_id": "sel.board",
                    "keys": ["ArrowLeft", "ArrowUp", "ArrowRight", "ArrowDown"],
                    "assertion_id": "tiles_move_within_board",
                },
                source="domain_default",
            ),
            ContractEvent(
                id="ev.restart",
                kind="restart",
                trigger="click",
                target="restart",
                handler="清空棋盘，按 initial_state 重新开始",
                depends_on=["ev.move"],
                params={"assertion_id": "restart_resets"},
                source="user_explicit",
            ),
        ],
        dependencies=[],
        provenance=ContractProvenance(
            requirement_digest=_requirement_digest(requirement, revision_note),
            requirement_quote=(requirement or "2048")[:400],
            created_by="rules+template",
            base_contract_id=parent.contract_id if parent else None,
        ),
    )
    contract.acceptance = assertions_from_contract(contract)
    target_score = _target_score(text)
    if target_score is not None and all(item.id != "score_expected" for item in contract.acceptance):
        contract.acceptance.insert(
            min(2, len(contract.acceptance)),
            AcceptanceAssertion(
                id="score_expected",
                source_quote=_SCORE_TARGET_RE.search(text).group(0).strip()[:200],
                primitive="text_value",
                target=_selector(contract, "sel.score", "#score"),
                missing_target="not_applicable",
                expectation=AcceptanceExpectation(
                    checks=[
                        _check(
                            "number",
                            _selector(contract, "sel.score", "#score"),
                            equals=target_score,
                        )
                    ]
                ),
            )
        )
    return contract


def _build_generic(
    requirement: str,
    *,
    revision_note: str,
    base_version_id: Optional[int],
    parent: Optional[ArtifactContract],
    plan: Optional[Any],
) -> ArtifactContract:
    features: List[ContractFeature] = []
    steps = getattr(plan, "steps", None) or (plan.get("steps") if isinstance(plan, dict) else None) or []
    for index, step in enumerate(steps[:12], start=1):
        title = str((step or {}).get("title") or "").strip()
        if title:
            features.append(
                ContractFeature(id=f"f{index}", statement=title[:200], source="model_inferred")
            )
    return ArtifactContract(
        contract_id=_contract_id(requirement, revision_note, base_version_id),
        base_version_id=base_version_id,
        app=ContractApp(
            type="generic",
            label="原型",
            runtime_kind="mixed",
            source="model_inferred",
            confidence="low",
        ),
        invariants=[],
        initial_state=[],
        display_samples=[],
        components=[],
        features=features,
        selectors=[],
        storage_keys=[],
        events=[],
        dependencies=[],
        acceptance=[],
        open_questions=[],
        provenance=ContractProvenance(
            requirement_digest=_requirement_digest(requirement, revision_note),
            requirement_quote=(requirement or "原型")[:400],
            created_by="rules",
            base_contract_id=parent.contract_id if parent else None,
        ),
    )


def build_contract(
    requirement: str,
    *,
    revision_note: str = "",
    base_version_id: Optional[int] = None,
    parent: Optional[ArtifactContract] = None,
    plan: Optional[Any] = None,
) -> ArtifactContract:
    """从需求与父契约构造新契约；2048 走领域模板，其它类型只保留明确信息。"""
    text = f"{requirement}\n{revision_note}".strip()
    detected = detect_app_type(text)
    # 2048 的修改意见常常只写“把初始棋子数从 2 改成 4”，不再重复应用名；
    # 父契约是 2048 且没有明确切换到其它应用时，沿用 2048 领域模板。
    inherited_2048 = (
        detected == "generic"
        and parent is not None
        and parent.app.type == GAME_2048
        and not any(hint in text for hint in ("待办", "清单", "计算器", "日历", "记事"))
    )
    if detected == GAME_2048 or inherited_2048:
        return _build_2048(
            requirement,
            revision_note=revision_note,
            base_version_id=base_version_id,
            parent=parent,
        )
    return _build_generic(
        requirement,
        revision_note=revision_note,
        base_version_id=base_version_id,
        parent=parent,
        plan=plan,
    )


def _check(kind: str, selector: str, **kwargs: Any) -> AcceptanceCheck:
    return AcceptanceCheck(kind=kind, selector=selector, **kwargs)


def _selector(contract: ArtifactContract, selector_id: str, fallback: str) -> str:
    return contract.selector(selector_id, fallback)


def _sanitize_assertion_id(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_-]+", "_", (value or "").lower()).strip("_")
    return (cleaned or fallback)[:32]


def _component_selector(contract: ArtifactContract, component_id: Optional[str]) -> str:
    if not component_id:
        return ""
    for selector in contract.selectors:
        if selector.component_id == component_id:
            return selector.selector
    return ""


def _resolve_target(
    contract: ArtifactContract,
    selector_id: Optional[str],
    component_id: Optional[str],
) -> str:
    if selector_id:
        resolved = contract.selector(selector_id, "")
        if resolved:
            return resolved
    return _component_selector(contract, component_id)


def _state_check(entry: InitialStateEntry, selector: str) -> Optional[AcceptanceCheck]:
    if not entry.assertion or not selector:
        return None
    if entry.assertion == "count":
        return _check("count", selector, equals=int(entry.value))
    if entry.assertion == "value":
        return _check("number", selector, equals=entry.value)
    if entry.assertion == "text_value":
        return _check("text", selector, equals=str(entry.value))
    return _check("count", selector, minimum=1)


def _state_assertions(contract: ArtifactContract) -> List[AcceptanceAssertion]:
    assertions: List[AcceptanceAssertion] = []
    for entry in contract.initial_state:
        if not entry.required or entry.apply_on == "restart":
            continue
        selector = _resolve_target(contract, entry.selector_id, entry.component_id)
        check = _state_check(entry, selector)
        if check is None:
            continue
        assertion_id = entry.assertion_id or _sanitize_assertion_id(
            f"state_{entry.key}", "state_initial"
        )
        assertions.append(
            AcceptanceAssertion(
                id=assertion_id,
                source_quote=entry.evidence[:200],
                primitive="initial_state",
                target=selector,
                missing_target="not_applicable",
                expectation=AcceptanceExpectation(checks=[check]),
            )
        )
    return assertions


def _grid_assertions(contract: ArtifactContract) -> List[AcceptanceAssertion]:
    assertions: List[AcceptanceAssertion] = []
    for invariant in contract.invariants:
        if invariant.kind != "grid" or not invariant.selector_id:
            continue
        selector = contract.selector(invariant.selector_id, "")
        rows = invariant.params.get("rows")
        cols = invariant.params.get("cols")
        if not selector or not isinstance(rows, int) or not isinstance(cols, int):
            continue
        assertion_id = str(
            invariant.params.get("assertion_id")
            or _sanitize_assertion_id(f"grid_{invariant.id}", "grid")
        )
        assertions.append(
            AcceptanceAssertion(
                id=assertion_id,
                source_quote=invariant.evidence[:200],
                primitive="count",
                target=selector,
                missing_target="not_applicable",
                expectation=AcceptanceExpectation(
                    checks=[_check("count", selector, equals=rows * cols)]
                ),
            )
        )
    return assertions


def _restart_assertion(contract: ArtifactContract) -> Optional[AcceptanceAssertion]:
    event = next((item for item in contract.events if item.kind == "restart"), None)
    if event is None:
        return None
    selector = _resolve_target(
        contract,
        str(event.params.get("selector_id") or ""),
        event.target,
    )
    if not selector:
        return None
    checks: List[AcceptanceCheck] = []
    quote = event.handler[:200]
    for entry in contract.initial_state:
        if entry.apply_on not in ("restart", "launch_and_restart"):
            continue
        check = _state_check(
            entry, _resolve_target(contract, entry.selector_id, entry.component_id)
        )
        if check is not None:
            checks.append(check)
    if not checks:
        return None
    assertion_id = str(
        event.params.get("assertion_id")
        or _sanitize_assertion_id(f"{event.id}_restart", "restart_resets")
    )
    return AcceptanceAssertion(
        id=assertion_id,
        source_quote=quote,
        primitive="post_interaction",
        target=selector,
        missing_target="not_applicable",
        expectation=AcceptanceExpectation(
            steps=[
                AcceptanceAction(type="click", selector=selector),
                AcceptanceAction(type="wait", millis=120),
            ],
            checks=checks[:5],
        ),
    )


def _move_assertion(contract: ArtifactContract) -> Optional[AcceptanceAssertion]:
    event = next((item for item in contract.events if item.kind == "move"), None)
    if event is None:
        return None
    selector = _resolve_target(
        contract,
        str(event.params.get("selector_id") or ""),
        event.target,
    )
    container = contract.selector(
        str(event.params.get("container_selector_id") or ""), ""
    )
    keys = event.params.get("keys") or []
    if not selector or not isinstance(keys, list) or not keys:
        return None
    steps: List[AcceptanceAction] = []
    for key in keys[:4]:
        steps.append(AcceptanceAction(type="key", key=str(key)))
        steps.append(AcceptanceAction(type="wait", millis=120))
    checks = [
        _check(
            "count",
            selector,
            minimum=float(event.params.get("minimum_count") or 1),
        )
    ]
    if container:
        checks.append(
            _check("geometry", selector, container=container, relation="inside")
        )
    assertion_id = str(
        event.params.get("assertion_id")
        or _sanitize_assertion_id(f"{event.id}_move", "move_within")
    )
    return AcceptanceAssertion(
        id=assertion_id,
        source_quote=event.handler[:200],
        primitive="post_interaction",
        target=selector,
        missing_target="not_applicable",
        expectation=AcceptanceExpectation(steps=steps, checks=checks),
    )


def _persistence_assertions(contract: ArtifactContract) -> List[AcceptanceAssertion]:
    assertions: List[AcceptanceAssertion] = []
    for storage in contract.storage_keys:
        selector = contract.selector(storage.selector_id or "", "")
        if not selector or not storage.assertion or storage.expected is None:
            continue
        if storage.assertion == "count":
            check = _check("count", selector, equals=storage.expected)
        elif storage.assertion == "text_value":
            check = _check("text", selector, equals=str(storage.expected))
        else:
            check = _check("number", selector, equals=storage.expected)
        assertions.append(
            AcceptanceAssertion(
                id=_sanitize_assertion_id(f"persist_{storage.key}", "persist"),
                source_quote=storage.purpose[:200],
                primitive="persistence",
                target=selector,
                missing_target="not_applicable",
                expectation=AcceptanceExpectation(reload=True, checks=[check]),
            )
        )
    return assertions


def assertions_from_contract(contract: ArtifactContract) -> List[AcceptanceAssertion]:
    """通用断言引擎：只消费契约字段，不出现应用类型分支。

    - 初始状态：entries 自己声明 assertion/selector 才生成；
    - 网格：invariant.kind=grid + rows/cols + selector；
    - 重开/移动：event.kind=restart/move + params；
    - 持久化：storage_key 自己声明 selector/assertion/expected。

    缺少字段或选择器时跳过，不猜默认值；跳过项由调用方在契约审计中体现。
    """
    assertions: List[AcceptanceAssertion] = []
    known: set[str] = set()

    def add(items: Iterable[Optional[AcceptanceAssertion]]) -> None:
        for item in items:
            if item is None or item.id in known:
                continue
            assertions.append(item)
            known.add(item.id)

    add(_state_assertions(contract))
    # 预声明/派生出的补充断言（如“分数显示改为 100”）优先于低优先级交互。
    add(contract.acceptance)
    add(_grid_assertions(contract))
    add([_restart_assertion(contract)])
    add([_move_assertion(contract)])
    add(_persistence_assertions(contract))
    return assertions[:5]


def contract_from_payload(payload: Any) -> Optional[ArtifactContract]:
    if isinstance(payload, ArtifactContract):
        return payload
    if isinstance(payload, str):
        payload = loads_json(payload)
    if not isinstance(payload, dict):
        return None
    try:
        return ArtifactContract.model_validate(payload)
    except Exception:  # noqa: BLE001 - 历史/损坏契约按缺失处理
        return None


def contract_from_outline(outline: Optional[Dict[str, Any]]) -> Optional[ArtifactContract]:
    if not isinstance(outline, dict):
        return None
    return contract_from_payload(outline.get("contract"))


def contract_from_version(version: Any) -> Optional[ArtifactContract]:
    if version is None:
        return None
    return contract_from_outline(loads_json(getattr(version, "outline_json", None)))


def contract_from_iteration(iteration: Any) -> Optional[ArtifactContract]:
    if iteration is None:
        return None
    plan = iteration.plan_payload() if hasattr(iteration, "plan_payload") else None
    if isinstance(plan, dict):
        contract = contract_from_payload(plan.get("contract"))
        if contract is not None:
            return contract
    outline = iteration.outline_payload() if hasattr(iteration, "outline_payload") else None
    return contract_from_outline(outline)


def contract_status(version: Any) -> str:
    return CONTRACT_STATUS_STORED if contract_from_version(version) is not None else CONTRACT_STATUS_MISSING


def core_state_changed(
    parent: Optional[ArtifactContract], current: ArtifactContract
) -> bool:
    """核心运行初始状态是否变化；用于优先走整页生成而不是区块补丁。"""
    if parent is None or parent.app.type != current.app.type:
        return parent is not None
    for key in ("board.rows", "board.cols", "score", "tiles.count", "tiles.spawn_values"):
        before = parent.state_value(key, None)
        after = current.state_value(key, None)
        if before != after:
            return True
    return False


def validate_final_contract(contract: ArtifactContract) -> ArtifactContract:
    """页面结构/生成阶段要求的分量；计划草稿允许为空。"""
    if contract.app.type == GAME_2048:
        missing = [
            key
            for key in ("board.rows", "board.cols", "score", "tiles.count")
            if contract.state_entry(key) is None
        ]
        if missing:
            raise ContractIncompleteError(missing)
        if not contract.components or not contract.features:
            raise ContractIncompleteError(["components", "features"])
    return contract


def apply_contract_patch(
    base: Optional[ArtifactContract],
    patch: Any,
) -> Tuple[ArtifactContract, List[Dict[str, Any]]]:
    """应用手动编辑契约 patch，返回（新契约，结构化差异）。

    白名单只允许 ``selectors`` / ``initial_state`` / ``display_samples`` /
    ``components``；合法字段之外的 section、未知键、身份不一致、patch 后契约
    不合法都抛 ``ContractPatchError``，绝不静默忽略（见设计 §8 D3）。
    """
    if base is None:
        raise ContractPatchError("no_base_contract")
    if isinstance(patch, dict):
        try:
            patch = ContractPatch.model_validate(patch)
        except ValidationError as exc:
            errors = exc.errors(include_context=False, include_url=False)
            forbidden = any(
                error.get("type") == "extra_forbidden"
                or (
                    error.get("type") == "literal_error"
                    and any(part in ("section", "op") for part in error.get("loc") or ())
                )
                for error in errors
            )
            raise ContractPatchError(
                "forbidden_patch" if forbidden else "invalid_patch",
                {"errors": errors},
            ) from exc
    if not isinstance(patch, ContractPatch):
        raise ContractPatchError("invalid_patch")

    payload = base.to_payload()
    changes: List[Dict[str, Any]] = []
    for operation in patch.operations:
        key_field = _PATCH_KEY_FIELDS[operation.section]
        items = list(payload.get(operation.section) or [])
        index = next(
            (
                position
                for position, item in enumerate(items)
                if isinstance(item, dict) and item.get(key_field) == operation.key
            ),
            -1,
        )
        if operation.op == "remove":
            if index < 0:
                raise ContractPatchError(
                    "unknown_key", {"section": operation.section, "key": operation.key}
                )
            before = items.pop(index)
            payload[operation.section] = items
            changes.append(
                {
                    "op": "remove",
                    "section": operation.section,
                    "key": operation.key,
                    "before": before,
                    "after": None,
                }
            )
            continue

        value = dict(operation.value or {})
        identity = value.get(key_field)
        if identity is None:
            value[key_field] = operation.key
        elif identity != operation.key:
            raise ContractPatchError(
                "key_mismatch",
                {
                    "section": operation.section,
                    "key": operation.key,
                    "value_key": identity,
                },
            )
        before = items[index] if index >= 0 else None
        if index >= 0:
            items[index] = value
        else:
            items.append(value)
        payload[operation.section] = items
        changes.append(
            {
                "op": "update" if before is not None else "add",
                "section": operation.section,
                "key": operation.key,
                "before": before,
                "after": value,
            }
        )

    try:
        contract = ArtifactContract.model_validate(payload)
    except ValidationError as exc:
        raise ContractPatchError(
            "invalid_contract",
            {"errors": exc.errors(include_context=False, include_url=False)},
        ) from exc
    try:
        validate_final_contract(contract)
    except ContractIncompleteError as exc:
        raise ContractPatchError("incomplete_contract", {"missing": exc.missing}) from exc
    return contract, changes


def reconcile_outline_contract(
    outline: Dict[str, Any],
    desired: ArtifactContract,
    *,
    allow_core_update: bool = False,
) -> Tuple[Dict[str, Any], ArtifactContract, Dict[str, Any]]:
    """把计划契约回填到页面结构；核心值冲突时阻断，用户明确变更时允许覆盖。"""
    updated = dict(outline or {})
    existing = contract_from_outline(updated)
    overridden: List[str] = []
    conflicts: List[Dict[str, Any]] = []
    if existing is not None:
        for entry in desired.initial_state:
            if not entry.required:
                continue
            before = existing.state_entry(entry.key)
            if before is None:
                conflicts.append({"key": entry.key, "reason": "missing"})
                continue
            if before.value != entry.value:
                if allow_core_update:
                    overridden.append(entry.key)
                else:
                    conflicts.append(
                        {
                            "key": entry.key,
                            "before": before.value,
                            "after": entry.value,
                            "reason": "value_mismatch",
                        }
                    )
    if conflicts:
        raise ContractConflictError(conflicts)
    replaced_invalid = existing is None and updated.get("contract") is not None
    updated["contract"] = desired.to_payload()
    return updated, desired, {
        "overridden": overridden,
        "source": "plan" if existing is None else "outline",
        "replaced_invalid_contract": replaced_invalid,
    }


def contract_prompt_blocks(contract: ArtifactContract) -> Dict[str, str]:
    """生成提示词的两个互斥区块；测试用它确认展示样例不会混入运行状态。"""
    initial = [
        {
            "key": item.key,
            "value": item.value,
            "apply_on": item.apply_on,
            "source": item.source,
        }
        for item in contract.initial_state
    ]
    samples = [
        {
            "key": item.key,
            "label": item.label,
            "value": item.value,
            "runtime": item.runtime,
            "render": item.render,
            "note": item.note,
        }
        for item in contract.display_samples
    ]
    return {
        "initial_state": json.dumps(initial, ensure_ascii=False),
        "display_samples": json.dumps(samples, ensure_ascii=False),
    }


def contract_manifest(contract: ArtifactContract, *, superseded: Optional[Iterable[str]] = None) -> Dict[str, Any]:
    """写进 context_manifest 的最小审计，不复制整份契约。"""
    return {
        "contract_id": contract.contract_id,
        "contract_version": contract.contract_version,
        "app_type": contract.app.type,
        "initial_state_keys": [item.key for item in contract.initial_state],
        "superseded_assertions": list(superseded or []),
    }
