"""契约变更审计：结构化差异与落库。

契约本身随版本行（``outline_json``）与 Iteration 保存；本模块只负责
“谁在何时改了什么、来源是手动编辑还是生成”，供版本审计回查（见设计 §1.3）。
"""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from models.studio_contract_revision import StudioContractRevision
from schemas.artifact_contract import ArtifactContract

SOURCE_MANUAL_EDIT = "manual_edit"
SOURCE_GENERATION = "generation"
ACTOR_USER = "user"
ACTOR_GENERATOR = "generator"

#: 列表型 section 的稳定身份字段；差异按它对齐，避免顺序变化被当成全量改写。
_SECTION_KEYS: Dict[str, str] = {
    "invariants": "id",
    "initial_state": "key",
    "display_samples": "key",
    "components": "id",
    "features": "id",
    "selectors": "id",
    "storage_keys": "key",
    "events": "id",
    "dependencies": "name",
    "acceptance": "id",
    "open_questions": "id",
}
#: 标量 section 整体比较；provenance/contract_id 属于生成噪声，不记入差异。
_SCALAR_SECTIONS: Tuple[str, ...] = ("app",)
_SKIP_SECTIONS = frozenset(
    {"provenance", "contract_id", "contract_version", "base_version_id", "truncated"}
)

#: 单次最多记录的差异条数，避免异常契约把审计表撑爆。
MAX_REVISION_CHANGES = 100


def _identity(section: str, item: Any) -> str:
    if isinstance(item, dict):
        key = item.get(_SECTION_KEYS.get(section, ""))
        if isinstance(key, str) and key:
            return key
    return json.dumps(item, ensure_ascii=False, sort_keys=True)[:200]


def _index(section: str, items: Sequence[Any]) -> Dict[str, Any]:
    return {_identity(section, item): item for item in items}


def diff_contracts(
    before: Optional[ArtifactContract],
    after: Optional[ArtifactContract],
) -> List[Dict[str, Any]]:
    """返回 ``[{op, section, key, before, after}]``；无变化返回空列表。"""
    before_payload = before.to_payload() if before is not None else {}
    after_payload = after.to_payload() if after is not None else {}
    changes: List[Dict[str, Any]] = []

    for section in _SCALAR_SECTIONS:
        old = before_payload.get(section)
        new = after_payload.get(section)
        if old != new:
            changes.append(
                {"op": "update", "section": section, "key": section, "before": old, "after": new}
            )

    sections = set(before_payload) | set(after_payload)
    for section in sorted(sections):
        if section in _SKIP_SECTIONS or section in _SCALAR_SECTIONS:
            continue
        old_items = before_payload.get(section)
        new_items = after_payload.get(section)
        # 首次生成没有父契约：缺失的一侧按空列表处理，逐项记为新增。
        if old_items is None and isinstance(new_items, list):
            old_items = []
        if new_items is None and isinstance(old_items, list):
            new_items = []
        if not isinstance(old_items, list) or not isinstance(new_items, list):
            if old_items != new_items:
                changes.append(
                    {
                        "op": "update",
                        "section": section,
                        "key": section,
                        "before": old_items,
                        "after": new_items,
                    }
                )
            continue
        old_index = _index(section, old_items)
        new_index = _index(section, new_items)
        for key in sorted(set(old_index) | set(new_index)):
            if key not in new_index:
                changes.append(
                    {"op": "remove", "section": section, "key": key, "before": old_index[key], "after": None}
                )
            elif key not in old_index:
                changes.append(
                    {"op": "add", "section": section, "key": key, "before": None, "after": new_index[key]}
                )
            elif old_index[key] != new_index[key]:
                changes.append(
                    {
                        "op": "update",
                        "section": section,
                        "key": key,
                        "before": old_index[key],
                        "after": new_index[key],
                    }
                )
        if len(changes) >= MAX_REVISION_CHANGES:
            break
    return changes[:MAX_REVISION_CHANGES]


async def record_revision(
    db: AsyncSession,
    *,
    user_id: str,
    project_id: int,
    version_id: Optional[int],
    iteration_id: Optional[int],
    source: str,
    actor: str,
    changes: Sequence[Dict[str, Any]],
) -> Optional[StudioContractRevision]:
    """写入一条契约变更审计；没有差异时不写空记录。"""
    if not changes:
        return None
    row = StudioContractRevision(
        user_id=user_id,
        project_id=project_id,
        version_id=version_id,
        iteration_id=iteration_id,
        source=source,
        actor=actor,
        changes_json=json.dumps(list(changes), ensure_ascii=False),
    )
    db.add(row)
    await db.flush()
    return row


def revision_payload(row: StudioContractRevision) -> Dict[str, Any]:
    """对外只读结构：不改写差异内容，不附带整份契约。"""
    try:
        changes = json.loads(row.changes_json or "[]")
    except (TypeError, ValueError):
        changes = []
    return {
        "id": row.id,
        "project_id": row.project_id,
        "version_id": row.version_id,
        "iteration_id": row.iteration_id,
        "source": row.source,
        "actor": row.actor,
        "changes": changes if isinstance(changes, list) else [],
        "created_at": row.created_at,
    }
