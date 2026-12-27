"""Phase 18 范围 7：版本详情只读组装。

本模块只读取已落库的版本、变更单与功能快照，不做推导式补算、不调用模型。
历史版本没有快照时返回 ``missing`` 标记，由前端显式说明“无快照”。
"""
from typing import Any, Dict, Optional, Tuple

from core.workspace import project_repo_dir, resolve_artifact_root
from models.studio_iterations import loads_json
from services import artifact_contract
from services.feature_contract import diff_features
from services.snapshot import SnapshotService

SNAPSHOT_STORED = "stored"
SNAPSHOT_MISSING = "missing"

DIFF_NO_PREVIOUS = "no_previous_version"
DIFF_CURRENT_MISSING = "current_snapshot_missing"
DIFF_PREVIOUS_MISSING = "previous_snapshot_missing"


def version_ref(version: Any) -> Optional[str]:
    """版本正文的读取引用：优先版本行当前提交，其次版本 tag。

    每次用户动作只产生一次草稿提交（行内 ``commit_sha`` 随之更新），只有显式
    “存为版本”才打 tag；因此没有 tag 的草稿版本同样可读，二者都没有才算缺失。
    """
    return getattr(version, "commit_sha", None) or getattr(version, "tag", None)


def read_version_artifact(version: Any) -> Optional[str]:
    """从 Git 仓库读版本入口文件；无提交/tag 或读取失败返回 None（前端显式标记缺失）。"""
    ref = version_ref(version)
    if not ref:
        return None
    try:
        repo = project_repo_dir(resolve_artifact_root(), version.user_id, version.project_id)
        return SnapshotService(repo).read_entry(ref)
    except Exception:  # noqa: BLE001 - 快照缺失/损坏按 missing 返回，不阻断版本详情
        return None


def stored_snapshot(version: Any) -> Optional[Dict[str, Any]]:
    """只认落库的 feature_snapshot；缺字段或形状不对都视为无快照。"""
    raw = loads_json(getattr(version, "feature_snapshot", None))
    if isinstance(raw, dict) and isinstance(raw.get("features"), list) and raw["features"]:
        return raw
    return None


def stored_outline(version: Any) -> Optional[Dict[str, Any]]:
    raw = loads_json(getattr(version, "outline_json", None))
    return raw if isinstance(raw, dict) else None


def build_feature_diff(
    current: Any, previous: Optional[Any]
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """相对上一版做确定性 diff；任一侧无快照时返回原因，不补算。"""
    current_snapshot = stored_snapshot(current)
    if current_snapshot is None:
        return None, DIFF_CURRENT_MISSING
    if previous is None:
        return None, DIFF_NO_PREVIOUS
    previous_snapshot = stored_snapshot(previous)
    if previous_snapshot is None:
        return None, DIFF_PREVIOUS_MISSING
    diff = diff_features(previous_snapshot, current_snapshot)
    return (
        {
            "previous_version_id": previous.id,
            "previous_version_tag": getattr(previous, "tag", None),
            "added": diff["added"],
            "removed": diff["removed"],
            "kept_count": len(diff["kept"]),
            "renamed": diff["renamed"],
        },
        None,
    )


def build_version_detail(
    version: Any,
    iteration: Optional[Any],
    previous: Optional[Any],
) -> Dict[str, Any]:
    """组装版本详情响应；所有字段都来自版本、变更单或快照的原始记录。"""
    snapshot = stored_snapshot(version)
    contract = artifact_contract.contract_from_version(version)
    diff, diff_reason = build_feature_diff(version, previous)

    manifest = iteration.context_manifest_dict() if iteration is not None else None
    fallback_reason = manifest.get("fallback_reason") if isinstance(manifest, dict) else None

    plan_summary = version.plan_summary
    if not plan_summary and iteration is not None:
        plan = iteration.plan_payload()
        if isinstance(plan, dict):
            plan_summary = plan.get("summary")

    return {
        "id": version.id,
        "project_id": version.project_id,
        "internal_version_no": version.internal_version_no,
        "label": version.label,
        "created_at": version.created_at,
        #: 版本层 tag：只有显式“存为版本”才有；为空表示这条记录仍是草稿。
        "tag": getattr(version, "tag", None),
        "acceptance_status": getattr(version, "acceptance_status", None),
        "plan_summary": plan_summary,
        "artifact_html": read_version_artifact(version),
        "change_kind": version.change_kind
        or (iteration.change_kind if iteration is not None else None),
        "generation_mode": version.generation_mode
        or (iteration.generation_mode if iteration is not None else None),
        "fallback_reason": fallback_reason,
        "requirement": iteration.requirement if iteration is not None else None,
        "revision_note": version.revision_note,
        "outline": stored_outline(version),
        # 历史版本没有契约时显式 missing，不回溯推导。
        "contract": contract.to_payload() if contract is not None else None,
        "contract_status": (
            artifact_contract.CONTRACT_STATUS_STORED
            if contract is not None
            else artifact_contract.CONTRACT_STATUS_MISSING
        ),
        "feature_snapshot": snapshot,
        "feature_snapshot_status": SNAPSHOT_STORED if snapshot else SNAPSHOT_MISSING,
        "previous_version": (
            {
                "id": previous.id,
                "internal_version_no": previous.internal_version_no,
                "tag": getattr(previous, "tag", None),
                "label": previous.label,
                "change_kind": getattr(previous, "change_kind", None),
                "created_at": previous.created_at,
            }
            if previous is not None
            else None
        ),
        "feature_diff": diff,
        "feature_diff_reason": diff_reason,
    }
