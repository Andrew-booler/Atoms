"""Phase 18 范围 6：功能契约与覆盖检查。

Outline 的 ``features`` 是版本级功能契约；本模块只做确定性快照、diff 与覆盖
判定，不调用模型。疑似静默移除功能时，由路由决定是否调用小模型确认，并把
确认结果写回覆盖结果与 ``context_manifest``。
"""
import re
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Tuple

from models.studio_iterations import loads_json

SNAPSHOT_VERSION = 1
MAX_FEATURES = 12
#: 分节与交互是版本结构契约，不能被显式 features 的条数上限挤掉；
#: 否则模型整页重写时，同名区块/同义交互会被误判成「移除」。
MAX_SECTION_FEATURES = 8
MAX_INTERACTION_FEATURES = 8
#: 契约 features 是版本级功能清单的来源之一，单独设上限，避免挤掉结构契约。
MAX_CONTRACT_FEATURES = 8

_REMOVAL_WORDS = (
    "删除",
    "移除",
    "去掉",
    "删掉",
    "不要",
    "取消",
    "remove",
    "delete",
)
_CLAUSE_RE = re.compile(r"[。；;！!？?\n]+")
_KEY_RE = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+")
#: 归一化匹配只保留字母、数字与汉字，丢掉标点/空白，降低中文改写造成的假移除。
_NORM_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")
_INTERACTION_PREFIXES = ("交互：", "交互:")


def feature_key(label: str, fallback: str = "feature") -> str:
    """把功能文案收敛成稳定 key；中英文都保留，空白与标点转短横线。"""
    key = _KEY_RE.sub("-", str(label or "")).strip("-").lower()
    return key or fallback


def normalize_label(label: str) -> str:
    """功能文案归一化：去标点/空白、去「交互：」前缀并小写，用于宽松匹配。"""
    text = str(label or "").strip()
    for prefix in _INTERACTION_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix) :]
            break
    return _NORM_RE.sub("", text.lower())


def _aliases(entry: Dict[str, Any]) -> set:
    """一条功能的匹配别名集合：key 与 label 的归一化结果。"""
    aliases = set()
    for value in (entry.get("key"), entry.get("label")):
        normalized = normalize_label(str(value or ""))
        if normalized:
            aliases.add(normalized)
    return aliases


def _normalize_entry(raw: Any, index: int) -> Optional[Dict[str, str]]:
    fallback = f"feature-{index}"
    if isinstance(raw, str):
        label = raw.strip()
        key = feature_key(label, fallback)
    elif isinstance(raw, dict):
        label = str(raw.get("label") or raw.get("name") or raw.get("title") or "").strip()
        key = str(raw.get("key") or "").strip() or feature_key(label, fallback)
    else:
        return None
    if not label:
        return None
    return {"key": key, "label": label}


def _collect(
    entries: Iterable[Any],
    *,
    source: str,
    features: List[Dict[str, str]],
    seen_keys: set,
    seen_labels: set,
    limit: int = MAX_FEATURES,
    max_added: Optional[int] = None,
) -> None:
    start = len(features)
    for index, raw in enumerate(entries, start=1):
        if max_added is not None and len(features) - start >= max_added:
            return
        if len(features) >= limit:
            return
        entry = _normalize_entry(raw, start + index)
        if entry is None:
            continue
        dedupe_key = entry["key"]
        suffix = 2
        while dedupe_key in seen_keys and entry["label"] not in seen_labels:
            dedupe_key = f"{entry['key']}-{suffix}"
            suffix += 1
        if dedupe_key in seen_keys or entry["label"] in seen_labels:
            continue
        seen_keys.add(dedupe_key)
        seen_labels.add(entry["label"])
        features.append({"key": dedupe_key, "label": entry["label"], "source": source})


def _contract_feature_entries(contract: Any) -> List[Dict[str, str]]:
    """把契约 features 归一成快照条目；只读 statement/id，不推导其它字段。"""
    if contract is None:
        return []
    raw_entries = contract.get("features") if isinstance(contract, dict) else getattr(
        contract, "features", None
    )
    entries: List[Dict[str, str]] = []
    for index, item in enumerate(raw_entries or [], start=1):
        if isinstance(item, dict):
            label = str(item.get("statement") or item.get("label") or "").strip()
            key = str(item.get("id") or "").strip()
        else:
            label = str(getattr(item, "statement", "") or "").strip()
            key = str(getattr(item, "id", "") or "").strip()
        if not label:
            continue
        entries.append({"key": f"contract:{key or index}", "label": label})
    return entries


def build_snapshot(
    outline: Optional[Dict[str, Any]], contract: Optional[Any] = None
) -> Dict[str, Any]:
    """把 Outline 与契约收敛为版本级功能快照。

    显式 ``outline.features`` 优先；同时补入分节、交互与契约 features，作为确定性
    契约补充。快照是版本与快照一一对应的落库内容（``feature_snapshot``），读取方
    只认这份清单，不临时推导。
    """
    source = "outline.features"
    features: List[Dict[str, str]] = []
    seen_keys: set = set()
    seen_labels: set = set()
    explicit = outline.get("features") if isinstance(outline, dict) else None
    if isinstance(explicit, list) and explicit:
        _collect(explicit, source="explicit", features=features, seen_keys=seen_keys, seen_labels=seen_labels)
    else:
        source = "derived"

    sections = outline.get("sections") if isinstance(outline, dict) else None
    if isinstance(sections, list):
        _collect(
            sections,
            source="section",
            features=features,
            seen_keys=seen_keys,
            seen_labels=seen_labels,
            limit=MAX_FEATURES + MAX_SECTION_FEATURES,
            max_added=MAX_SECTION_FEATURES,
        )

    interactions = outline.get("interactions") if isinstance(outline, dict) else None
    if isinstance(interactions, list):
        _collect(
            [f"交互：{item}" if isinstance(item, str) else item for item in interactions],
            source="interaction",
            features=features,
            seen_keys=seen_keys,
            seen_labels=seen_labels,
            limit=MAX_FEATURES + MAX_SECTION_FEATURES + MAX_INTERACTION_FEATURES,
            max_added=MAX_INTERACTION_FEATURES,
        )

    _collect(
        _contract_feature_entries(contract),
        source="contract",
        features=features,
        seen_keys=seen_keys,
        seen_labels=seen_labels,
        limit=(
            MAX_FEATURES
            + MAX_SECTION_FEATURES
            + MAX_INTERACTION_FEATURES
            + MAX_CONTRACT_FEATURES
        ),
        max_added=MAX_CONTRACT_FEATURES,
    )

    snapshot: Dict[str, Any] = {
        "version": SNAPSHOT_VERSION,
        "source": source,
        "features": features,
    }
    if isinstance(outline, dict):
        snapshot["title"] = str(outline.get("title") or "")
    contract_id = (
        contract.get("contract_id")
        if isinstance(contract, dict)
        else getattr(contract, "contract_id", None)
    )
    if contract_id:
        snapshot["contract_id"] = str(contract_id)
    return snapshot


def snapshot_from_version(version: Any) -> Optional[Dict[str, Any]]:
    """读取版本快照；旧版本没有快照时退回其 Outline 做确定性推导。"""
    raw = loads_json(getattr(version, "feature_snapshot", None))
    if isinstance(raw, dict) and isinstance(raw.get("features"), list) and raw["features"]:
        return raw
    outline = loads_json(getattr(version, "outline_json", None))
    if isinstance(outline, dict):
        contract_payload = outline.get("contract")
        return build_snapshot(
            outline, contract_payload if isinstance(contract_payload, dict) else None
        )
    return None


def _normalized_contains(left: str, right: str) -> bool:
    """归一化后一个标签包含另一个；英文短词要求至少 4 个字符，避免误命中。"""
    if not left or not right:
        return False
    short, long = (left, right) if len(left) <= len(right) else (right, left)
    if len(short) < 2:
        return False
    if short.isascii() and len(short) < 4:
        return False
    return short in long


def _labels_similar(left: str, right: str) -> bool:
    """判断两条归一化功能文案是否指向同一功能。

    优先包含关系；中文改写通常保留较长公共片段，因此再用最长公共片段
    覆盖率兜底；完全不同的功能不会达到阈值，仍会被判为移除。
    """
    if not left or not right:
        return False
    if left == right or _normalized_contains(left, right):
        return True
    matcher = SequenceMatcher(None, left, right)
    longest = matcher.find_longest_match(0, len(left), 0, len(right)).size
    shorter = min(len(left), len(right))
    if longest >= 6 and shorter and longest / shorter >= 0.6:
        return True
    return matcher.ratio() >= 0.72


def _aliases_similar(left: set, right: set) -> bool:
    return any(_labels_similar(a, b) for a in left for b in right)


def diff_features(parent: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    """对比两个快照，返回新增、移除、保留与改名。

    匹配先按 key 精确命中，再按归一化后的 key/label 宽松命中，最后按归一化文案
    的相似度兜底；区块改名但 key 未变、交互被同义改写都不会被误判为「移除」。
    一个当前功能只能匹配一条父功能。
    """
    parent_features = [item for item in parent.get("features") or [] if isinstance(item, dict)]
    current_features = [item for item in current.get("features") or [] if isinstance(item, dict)]

    matched_parent: Dict[int, int] = {}
    used_current: set = set()
    # 第一轮按 key 精确匹配，保持历史语义；第二轮再放宽到归一化别名。
    for index, item in enumerate(parent_features):
        key = str(item.get("key") or "")
        if not key:
            continue
        for current_index, candidate in enumerate(current_features):
            if current_index in used_current:
                continue
            if str(candidate.get("key") or "") == key:
                matched_parent[index] = current_index
                used_current.add(current_index)
                break
    for index, item in enumerate(parent_features):
        if index in matched_parent:
            continue
        aliases = _aliases(item)
        if not aliases:
            continue
        for current_index, candidate in enumerate(current_features):
            if current_index in used_current:
                continue
            if aliases & _aliases(candidate):
                matched_parent[index] = current_index
                used_current.add(current_index)
                break
    # 第三轮：同义改写（同源优先）。真实删除的功能与现存功能差异足够大，
    # 不会命中相似度阈值，仍会进入 removed 并触发确认。
    for index, item in enumerate(parent_features):
        if index in matched_parent:
            continue
        aliases = _aliases(item)
        if not aliases:
            continue
        best: Optional[Tuple[float, int]] = None
        for current_index, candidate in enumerate(current_features):
            if current_index in used_current:
                continue
            candidate_aliases = _aliases(candidate)
            if not candidate_aliases or not _aliases_similar(aliases, candidate_aliases):
                continue
            score = max(
                SequenceMatcher(None, a, b).ratio()
                for a in aliases
                for b in candidate_aliases
                if a and b
            )
            if item.get("source") == candidate.get("source"):
                score += 0.05
            if best is None or score > best[0]:
                best = (score, current_index)
        if best is not None:
            matched_parent[index] = best[1]
            used_current.add(best[1])

    added = [
        item for index, item in enumerate(current_features) if index not in used_current
    ]
    removed = [
        item for index, item in enumerate(parent_features) if index not in matched_parent
    ]
    kept = [current_features[matched_parent[index]] for index in range(len(parent_features)) if index in matched_parent]
    renamed = []
    for parent_index, current_index in matched_parent.items():
        before = parent_features[parent_index]
        after = current_features[current_index]
        if str(before.get("key")) != str(after.get("key")) or before.get("label") != after.get("label"):
            renamed.append(
                {
                    "key": after.get("key"),
                    "from": before.get("label"),
                    "to": after.get("label"),
                }
            )
    return {"added": added, "removed": removed, "kept": kept, "renamed": renamed}


def _removal_intent(text: str, token: str) -> bool:
    """同一分句内同时出现功能文案与删除词，才算明确要求删除。"""
    if not token:
        return False
    needle = token.lower()
    for clause in _CLAUSE_RE.split(text or ""):
        lower = clause.lower()
        if needle in lower and any(word in lower for word in _REMOVAL_WORDS):
            return True
    return False


def _still_present(entry: Dict[str, Any], current_labels: List[str]) -> bool:
    """旧功能文案仍以同义形式出现在当前快照中时，视为改名或搬移，而不是移除。"""
    label = str(entry.get("label") or "")
    if len(label) < 2:
        return False
    normalized = normalize_label(label)
    if not normalized:
        return False
    for other in current_labels:
        other_normalized = normalize_label(other)
        if other_normalized and _labels_similar(normalized, other_normalized):
            return True
    return False


def check_coverage(
    parent: Dict[str, Any],
    current: Dict[str, Any],
    *,
    requirement: str = "",
    revision_note: str = "",
) -> Dict[str, Any]:
    """确定性功能覆盖检查：先区分可解释移除与疑似静默移除。"""
    diff = diff_features(parent, current)
    text = f"{requirement}\n{revision_note}".strip()
    current_labels = [str(item.get("label") or "") for item in current.get("features") or []]
    explained: List[Dict[str, Any]] = []
    unexplained: List[Dict[str, Any]] = []
    for entry in diff["removed"]:
        label = str(entry.get("label") or "")
        key = str(entry.get("key") or "")
        if _removal_intent(text, label) or _removal_intent(text, key):
            explained.append({**entry, "reason": "requirement_explicit"})
        elif _still_present(entry, current_labels):
            explained.append({**entry, "reason": "still_present"})
        else:
            unexplained.append({**entry, "reason": "not_mentioned"})

    result: Dict[str, Any] = {
        "parent_source": parent.get("source"),
        "current_source": current.get("source"),
        "added": diff["added"],
        "removed": diff["removed"],
        "kept_count": len(diff["kept"]),
        "renamed": diff["renamed"],
        "explained_removals": explained,
        "unexplained_removals": unexplained,
        "confirmation": None,
        "action": "pass",
    }
    if unexplained:
        result["action"] = "needs_confirmation"
    return result


def apply_confirmation(
    coverage: Dict[str, Any], decision: Optional[Dict[str, Any]]
) -> Dict[str, Any]:
    """写入小模型确认结果；缺失或调用失败按 flagged 处理，不阻断生成。"""
    if not coverage.get("unexplained_removals"):
        return coverage
    if not decision:
        coverage["confirmation"] = {
            "decision": "unavailable",
            "reason": "confirmation_unavailable",
        }
        coverage["action"] = "flagged"
        return coverage
    intended = bool(
        decision.get("removal_intended")
        if "removal_intended" in decision
        else decision.get("intended")
    )
    coverage["confirmation"] = {
        "decision": "intended" if intended else "not_intended",
        "reason": str(decision.get("reason") or "")[:200],
        "model": decision.get("model"),
    }
    coverage["action"] = "confirmed" if intended else "flagged"
    return coverage


def requires_confirmation(
    coverage: Optional[Dict[str, Any]], *, user_confirmed: bool = False
) -> bool:
    """未解释的移除是否需要用户确认后才能发布；已确认或无需确认时返回 False。"""
    if user_confirmed or not coverage:
        return False
    if coverage.get("action") in ("pass", "confirmed"):
        return False
    return bool(coverage.get("unexplained_removals"))


def mark_user_confirmed(coverage: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """记录「用户已确认保留本次移除」；只补审计字段，不改写原有判定。"""
    if not coverage:
        return coverage
    coverage["user_confirmed"] = True
    return coverage


def feature_labels(snapshot: Optional[Dict[str, Any]]) -> List[str]:
    """取快照中的功能文案，用于生成时的「必须保留」契约。"""
    if not isinstance(snapshot, dict):
        return []
    labels: List[str] = []
    for item in snapshot.get("features") or []:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if label:
            labels.append(label)
    return labels


def merge_parent_features(
    outline: Optional[Dict[str, Any]],
    parent_snapshot: Optional[Dict[str, Any]],
    *,
    requirement: str,
    revision_note: str = "",
) -> Dict[str, Any]:
    """全量重建 Outline 后把父版本功能并入：未明确要求删除的旧功能默认保留。"""
    if not isinstance(outline, dict):
        return outline or {}
    parent_labels = feature_labels(parent_snapshot)
    if not parent_labels:
        return outline
    merged = dict(outline)
    features = [str(item).strip() for item in outline.get("features") or [] if str(item).strip()]
    text = f"{requirement}\n{revision_note or ''}".strip()
    known = {normalize_label(item) for item in features}
    known.discard("")
    for entry in parent_snapshot.get("features") or []:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or "").strip()
        normalized = normalize_label(label)
        if not label or not normalized or normalized in known:
            continue
        if _removal_intent(text, label) or _removal_intent(text, str(entry.get("key") or "")):
            continue
        if _still_present(entry, features):
            continue
        features.append(label)
        known.add(normalized)
        if len(features) >= MAX_FEATURES:
            break
    merged["features"] = features
    return merged


def warning_text(coverage: Optional[Dict[str, Any]]) -> str:
    """把疑似静默移除转成用户可见的显式说明；确认移除时不提示。"""
    if not coverage or coverage.get("action") == "confirmed" or coverage.get("user_confirmed"):
        return ""
    labels = [
        str(entry.get("label") or "")
        for entry in coverage.get("unexplained_removals") or []
        if str(entry.get("label") or "").strip()
    ]
    if not labels:
        return ""
    return (
        f"\n注意：本次变更可能移除了未在需求中明确说明的功能：{'、'.join(labels[:5])}；"
        "已记录待确认。"
    )


def confirm_payload(
    requirement: str,
    removed: List[Dict[str, Any]],
    retained: List[str],
) -> Tuple[str, str]:
    """构造小模型确认提示词；只送功能文案与需求，不送完整 HTML。"""
    removed_labels = [str(item.get("label") or "") for item in removed if item.get("label")]
    system = "你是需求审查助手。只输出合法 JSON，不要解释。"
    user = (
        "判断下面这些旧功能是否被本次需求明确要求删除。\n"
        f"本次需求：{requirement}\n"
        f"疑似被移除的功能：{removed_labels}\n"
        f"当前仍保留的功能：{retained[:12]}\n"
        '返回 JSON：{"removal_intended": true|false, "reason": "≤40字说明"}；'
        "只有需求明确要求删除或替换时才为 true。"
    )
    return system, user
