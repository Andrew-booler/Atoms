"""Phase 18 范围 6：功能契约与覆盖检查。

Outline 的 ``features`` 是版本级功能契约；本模块只做确定性快照、diff 与覆盖
判定，不调用模型。疑似静默移除功能时，由路由决定是否调用小模型确认，并把
确认结果写回覆盖结果与 ``context_manifest``。
"""
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from models.studio_iterations import loads_json

SNAPSHOT_VERSION = 1
MAX_FEATURES = 12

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


def feature_key(label: str, fallback: str = "feature") -> str:
    """把功能文案收敛成稳定 key；中英文都保留，空白与标点转短横线。"""
    key = _KEY_RE.sub("-", str(label or "")).strip("-").lower()
    return key or fallback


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
) -> None:
    for index, raw in enumerate(entries, start=1):
        if len(features) >= limit:
            return
        entry = _normalize_entry(raw, len(features) + index)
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


def build_snapshot(outline: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把 Outline 收敛为版本级功能快照。

    显式 ``outline.features`` 优先；同时补入分节与交互作为确定性契约补充，
    这样区块被删除时即使模型没有更新 features 也能被发现。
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
        _collect(sections, source="section", features=features, seen_keys=seen_keys, seen_labels=seen_labels)

    interactions = outline.get("interactions") if isinstance(outline, dict) else None
    if isinstance(interactions, list):
        _collect(
            [f"交互：{item}" if isinstance(item, str) else item for item in interactions],
            source="interaction",
            features=features,
            seen_keys=seen_keys,
            seen_labels=seen_labels,
        )

    snapshot: Dict[str, Any] = {
        "version": SNAPSHOT_VERSION,
        "source": source,
        "features": features,
    }
    if isinstance(outline, dict):
        snapshot["title"] = str(outline.get("title") or "")
    return snapshot


def snapshot_from_version(version: Any) -> Optional[Dict[str, Any]]:
    """读取版本快照；旧版本没有快照时退回其 Outline 做确定性推导。"""
    raw = loads_json(getattr(version, "feature_snapshot", None))
    if isinstance(raw, dict) and isinstance(raw.get("features"), list) and raw["features"]:
        return raw
    outline = loads_json(getattr(version, "outline_json", None))
    if isinstance(outline, dict):
        return build_snapshot(outline)
    return None


def diff_features(parent: Dict[str, Any], current: Dict[str, Any]) -> Dict[str, Any]:
    """按 key 对比两个快照，返回新增、移除、保留与改名。"""
    parent_features = [item for item in parent.get("features") or [] if isinstance(item, dict)]
    current_features = [item for item in current.get("features") or [] if isinstance(item, dict)]
    parent_by = {str(item.get("key")): item for item in parent_features}
    current_by = {str(item.get("key")): item for item in current_features}

    added = [item for item in current_features if str(item.get("key")) not in parent_by]
    removed = [item for item in parent_features if str(item.get("key")) not in current_by]
    kept = [item for item in current_features if str(item.get("key")) in parent_by]
    renamed = [
        {
            "key": item.get("key"),
            "from": parent_by[str(item.get("key"))].get("label"),
            "to": item.get("label"),
        }
        for item in kept
        if parent_by[str(item.get("key"))].get("label") != item.get("label")
    ]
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
    """旧功能文案仍出现在当前快照中时视为改名或搬移，而不是移除。"""
    label = str(entry.get("label") or "")
    if len(label) < 2:
        return False
    return any(label in other or other in label for other in current_labels)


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


def warning_text(coverage: Optional[Dict[str, Any]]) -> str:
    """把疑似静默移除转成用户可见的显式说明；确认移除时不提示。"""
    if not coverage or coverage.get("action") == "confirmed":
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
