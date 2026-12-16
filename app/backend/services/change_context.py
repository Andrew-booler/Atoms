"""Phase 18 批次 3：ChangeContext 分层与 token 预算。

把散落在路由与提示词中的 requirement、plan、outline、父产物与项目上下文
收敛为 L0–L3 四层，按阶段预算裁剪，并生成可审计的 ``context_manifest``。

分层：
- L0 本次变更（必保）：需求、功能契约、生成规则、计划摘要、Outline 紧凑版
- L1 项目长期上下文：Phase 11 的 BM25 检索结果
- L2 父产物相关分节：从父版本 HTML 中确定性选取相关 section
- L3 工具上下文：Phase 5 工具框架注入的只读上下文

裁剪顺序固定为 L3 → L1 → L2 → L0；L0 中的需求永不丢弃。
"""
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from services.project_context import estimate_tokens

LAYER_LABELS: Dict[str, str] = {
    "L0": "本次变更（必保）",
    "L1": "项目长期上下文（BM25）",
    "L2": "父产物相关分节",
    "L3": "工具上下文",
}

STAGE_BUDGETS: Dict[str, int] = {"plan": 3000, "outline": 4500, "artifact": 5000}
LAYER_BUDGETS: Dict[str, Dict[str, int]] = {
    "plan": {"L0": 1200, "L1": 500, "L2": 1200, "L3": 100},
    "outline": {"L0": 1500, "L1": 800, "L2": 2000, "L3": 200},
    "artifact": {"L0": 1500, "L1": 800, "L2": 2500, "L3": 200},
}
TRIM_ORDER: Tuple[str, ...] = ("L3", "L1", "L2", "L0")

STAGE_RULES: Dict[str, str] = {
    "plan": (
        "修改类需求默认做最小改动：只规划本次目标；未在本次请求中要求移除的旧功能一律保留，"
        "不得静默删除。"
    ),
    "outline": (
        "修改类需求默认做最小改动，只调整目标区块；未在本次请求中要求移除的旧功能必须写入 "
        "sections / interactions，不得静默删除。"
    ),
    "artifact": (
        "只修改本次需求涉及的区块；未在本次请求中要求移除的旧功能与交互必须保留，"
        "只输出完整单文件 HTML，禁止外部资源。"
    ),
}

_SECTION_RE = re.compile(r"<section\b([^>]*)>(.*?)</section>", re.IGNORECASE | re.DOTALL)
_MAIN_RE = re.compile(r"<main\b([^>]*)>(.*?)</main>", re.IGNORECASE | re.DOTALL)
#: 优先按产物稳定标记切分：父产物使用 atoms:section，而不是语义 <section>。
_ATOMS_SECTION_RE = re.compile(
    r"<!--\s*atoms:section\s+id=\"?([A-Za-z0-9_\-\u4e00-\u9fff]+)\"?\s*-->"
    r"(.*?)"
    r"<!--\s*/atoms:section\s*-->",
    re.DOTALL,
)
_HEADING_RE = re.compile(r"<h[1-3]\b[^>]*>(.*?)</h[1-3]>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[A-Za-z0-9_]{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]{2}")


@dataclass
class ContextItem:
    key: str
    label: str
    text: str
    tokens: int
    included: bool = True
    trimmed: bool = False
    mandatory: bool = False
    reason: Optional[str] = None

    def manifest(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "included": self.included,
            "trimmed": self.trimmed,
            "mandatory": self.mandatory,
            "tokens": self.tokens,
            "chars": len(self.text),
            "reason": self.reason,
        }


@dataclass
class ContextLayer:
    key: str
    budget: int
    text: str = ""
    items: List[ContextItem] = field(default_factory=list)
    truncated: bool = False
    overflow: bool = False

    @property
    def estimated_tokens(self) -> int:
        return estimate_tokens(self.text)

    def manifest(self) -> Dict[str, Any]:
        return {
            "layer": self.key,
            "label": LAYER_LABELS[self.key],
            "budget": self.budget,
            "included": bool(self.text.strip()),
            "truncated": self.truncated,
            "overflow": self.overflow,
            "estimated_tokens": self.estimated_tokens,
            "chars": len(self.text),
            "items": [item.manifest() for item in self.items],
        }


@dataclass
class ChangeContext:
    text: str
    manifest: Dict[str, Any]
    layers: List[ContextLayer]


def _trim_text(text: str, budget: int) -> Tuple[str, bool]:
    """按 token 预算二分截断文本；预算 <=0 时返回空串。"""
    if not text or budget <= 0:
        return "", bool(text)
    if estimate_tokens(text) <= budget:
        return text, False
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if estimate_tokens(text[:middle] + "\n…（已裁剪）") <= budget:
            low = middle
        else:
            high = middle - 1
    return text[:low].rstrip() + "\n…（已裁剪）", True


def _plan_summary(plan: Optional[Dict[str, Any]]) -> str:
    if not plan:
        return ""
    summary = str(plan.get("summary") or "").strip()
    steps = plan.get("steps") or []
    labels = [
        str(step.get("title") or "").strip()
        for step in steps
        if isinstance(step, dict) and str(step.get("title") or "").strip()
    ]
    if labels:
        return f"{summary}；步骤：{'、'.join(labels[:6])}"
    return summary


def _outline_compact(outline: Optional[Dict[str, Any]]) -> str:
    if not outline:
        return ""
    title = str(outline.get("title") or "").strip()
    sections = [
        str(section.get("name") or "").strip()
        for section in outline.get("sections") or []
        if isinstance(section, dict) and str(section.get("name") or "").strip()
    ]
    interactions = [str(item).strip() for item in outline.get("interactions") or [] if str(item).strip()]
    parts = []
    if title:
        parts.append(f"应用名：{title}")
    if sections:
        parts.append("分节：" + "、".join(sections[:8]))
    if interactions:
        parts.append("交互：" + "；".join(interactions[:8]))
    return "\n".join(parts)


def _feature_contract(outline: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """优先使用 outline.features；尚未引入 features 时从分节与交互确定性推导。"""
    if not outline:
        return "", "missing"
    features = outline.get("features")
    if isinstance(features, list) and features:
        labels = [str(item).strip() for item in features if str(item).strip()]
        return "；".join(labels[:12]), "outline.features"
    sections = [
        str(section.get("name") or "").strip()
        for section in outline.get("sections") or []
        if isinstance(section, dict) and str(section.get("name") or "").strip()
    ]
    interactions = [str(item).strip() for item in outline.get("interactions") or [] if str(item).strip()]
    labels = sections + interactions
    return "；".join(labels[:12]), "derived"


def _build_l0(
    *,
    stage: str,
    requirement: str,
    plan: Optional[Dict[str, Any]],
    outline: Optional[Dict[str, Any]],
    feature_contract: Optional[Sequence[str]],
) -> ContextLayer:
    budget = LAYER_BUDGETS[stage]["L0"]
    contract_text, contract_source = _feature_contract(outline)
    if feature_contract:
        contract_text = "；".join(str(item).strip() for item in feature_contract if str(item).strip())
        contract_source = "parent_snapshot"
    parent_contract = "；".join(
        str(item).strip() for item in (feature_contract or []) if str(item).strip()
    )
    plan_summary = _plan_summary(plan)
    items = [
        ContextItem("requirement", "本次需求", f"需求：{requirement.strip()}", estimate_tokens(requirement), mandatory=True),
        ContextItem(
            "parent_contract",
            "必须保留的旧功能（父版本契约）",
            f"必须保留的旧功能（父版本契约，除本次需求明确要求删除外不得移除）：{parent_contract}",
            estimate_tokens(parent_contract),
            mandatory=True,
        ),
        ContextItem("features", "功能契约", f"功能契约（{contract_source}）：{contract_text}", estimate_tokens(contract_text)),
        ContextItem("rules", "生成规则", STAGE_RULES[stage], estimate_tokens(STAGE_RULES[stage])),
        ContextItem("plan", "计划摘要", plan_summary, estimate_tokens(plan_summary)),
        ContextItem("outline", "Outline 紧凑版", _outline_compact(outline), estimate_tokens(_outline_compact(outline))),
    ]
    if not parent_contract:
        # 没有父版本契约时该条为空，不占预算也不出现在提示词里。
        next(item for item in items if item.key == "parent_contract").included = False
    total = sum(item.tokens for item in items if item.included)
    # 固定裁剪顺序：Outline → 计划摘要 → 生成规则 → 版本功能清单；
    # 需求与父版本契约是硬约束，永不裁剪。
    for key in ("outline", "plan", "rules", "features"):
        if total <= budget:
            break
        item = next(row for row in items if row.key == key)
        if item.included and item.tokens:
            item.included = False
            item.trimmed = True
            item.reason = "L0 budget"
            total -= item.tokens
    parts = [f"{item.label}：{item.text}" for item in items if item.included and item.text]
    text = "\n".join(parts)
    layer = ContextLayer("L0", budget, text, items)
    layer.overflow = estimate_tokens(text) > budget
    return layer


def _keywords(text: str) -> set:
    lower = (text or "").lower()
    return set(_WORD_RE.findall(lower)) | set(_CJK_RE.findall(lower))


def _section_label(attrs: str, body: str, index: int) -> str:
    id_match = re.search(r"id=[\"']([^\"']+)[\"']", attrs or "")
    if id_match:
        return id_match.group(1)
    heading = _HEADING_RE.search(body or "")
    if heading:
        text = _TAG_RE.sub("", heading.group(1)).strip()
        if text:
            return text[:24]
    return f"section-{index}"


def _extract_sections(html: str) -> List[ContextItem]:
    """按 atoms:section 标记切分父产物；历史产物再退回 <section>/<main>。"""
    source = html or ""
    marked = list(_ATOMS_SECTION_RE.finditer(source))
    if marked:
        return [
            ContextItem(
                f"section-{index}",
                match.group(1),
                match.group(0),
                estimate_tokens(match.group(0)),
            )
            for index, match in enumerate(marked, start=1)
        ]
    matches = list(_SECTION_RE.finditer(source))
    if not matches:
        matches = list(_MAIN_RE.finditer(source))
    if not matches:
        return [ContextItem("whole", "整页", source, estimate_tokens(source))]
    return [
        ContextItem(
            f"section-{index}",
            _section_label(match.group(1), match.group(2), index),
            match.group(0),
            estimate_tokens(match.group(0)),
        )
        for index, match in enumerate(matches, start=1)
    ]


def _build_l2(
    stage: str,
    *,
    parent_html: Optional[str],
    requirement: str,
    outline: Optional[Dict[str, Any]],
) -> ContextLayer:
    budget = LAYER_BUDGETS[stage]["L2"]
    layer = ContextLayer("L2", budget)
    if not parent_html:
        return layer
    items = _extract_sections(parent_html)
    query = _keywords(requirement + "\n" + _outline_compact(outline))
    ranked = sorted(
        enumerate(items),
        key=lambda pair: (-len(query & _keywords(pair[1].text)), pair[0]),
    )
    remaining = budget
    parts: List[str] = []
    for _, item in ranked:
        if remaining <= 0:
            item.included = False
            item.trimmed = True
            item.reason = "L2 budget"
            continue
        clipped, truncated = _trim_text(item.text, remaining)
        if not clipped:
            item.included = False
            item.trimmed = True
            item.reason = "L2 budget"
            continue
        item.text = clipped
        item.tokens = estimate_tokens(clipped)
        item.trimmed = truncated
        remaining -= item.tokens
        parts.append(f"[{item.label}]\n{clipped}")
    layer.items = items
    layer.text = "\n\n".join(parts)
    layer.truncated = any(item.trimmed or not item.included for item in items)
    return layer


def _build_plain_layer(stage: str, key: str, text: str) -> ContextLayer:
    layer = ContextLayer(key, LAYER_BUDGETS[stage][key])
    clipped, truncated = _trim_text(text or "", layer.budget)
    layer.text = clipped
    layer.truncated = truncated
    return layer


def _fit_stage(layers: List[ContextLayer], stage_budget: int) -> List[str]:
    """按 L3 → L1 → L2 顺序整体压缩；L0 只允许已有的内部裁剪。"""
    trimmed: List[str] = [
        layer.key for layer in layers if layer.key != "L0" and layer.truncated
    ]
    total = sum(layer.estimated_tokens for layer in layers)
    if total <= stage_budget:
        return trimmed
    for key in TRIM_ORDER:
        if total <= stage_budget:
            break
        layer = next(row for row in layers if row.key == key)
        if key == "L0":
            continue
        excess = total - stage_budget
        keep = max(0, layer.estimated_tokens - excess)
        layer.text, truncated = _trim_text(layer.text, keep)
        layer.truncated = layer.truncated or truncated
        if truncated and key not in trimmed:
            trimmed.append(key)
        total = sum(row.estimated_tokens for row in layers)
    return trimmed


def build_change_context(
    *,
    stage: str,
    requirement: str,
    project_context_text: str = "",
    tools_context_text: str = "",
    tool_results_text: str = "",
    plan: Optional[Dict[str, Any]] = None,
    outline: Optional[Dict[str, Any]] = None,
    parent_html: Optional[str] = None,
    feature_contract: Optional[Sequence[str]] = None,
    project_name: str = "",
) -> ChangeContext:
    """组装 L0–L3 上下文，返回提示词文本与可审计 manifest。"""
    if stage not in STAGE_BUDGETS:
        raise ValueError(f"不支持的上下文阶段: {stage}")
    l0 = _build_l0(
        stage=stage,
        requirement=requirement,
        plan=plan,
        outline=outline,
        feature_contract=feature_contract,
    )
    l1 = _build_plain_layer(stage, "L1", project_context_text)
    l2 = _build_l2(stage, parent_html=parent_html, requirement=requirement, outline=outline)
    # L3 合并工具上下文与“已执行的写工具结果”，保证恢复生成时结果必进提示词。
    l3 = _build_plain_layer(
        stage, "L3", "\n\n".join(text for text in (tools_context_text, tool_results_text) if text)
    )
    layers = [l0, l1, l2, l3]
    stage_budget = STAGE_BUDGETS[stage]
    trimmed_layers = _fit_stage(layers, stage_budget)

    blocks: List[str] = []
    for layer in layers:
        if layer.text.strip():
            blocks.append(f"【{layer.key} {LAYER_LABELS[layer.key]}】\n{layer.text}")
    text = ""
    if blocks:
        text = "以下是本次变更的分层上下文，请全部纳入考虑；L0 的需求不得丢弃。\n\n" + "\n\n".join(blocks)

    total = sum(layer.estimated_tokens for layer in layers)
    manifest = {
        "stage": stage,
        "project_name": project_name,
        "stage_budget": stage_budget,
        "total_estimated_tokens": total,
        "trim_order": list(TRIM_ORDER),
        "trimmed_layers": trimmed_layers,
        "requirement_included": True,
        "layers": [layer.manifest() for layer in layers],
    }
    return ChangeContext(text=text, manifest=manifest, layers=layers)
