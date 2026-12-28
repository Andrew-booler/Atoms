"""仓库与数据库对账：只做检测与最小修复（登记审计），不自动删除。

覆盖四类不一致：
- 孤儿提交：仓库里有 tag，但数据库没有对应版本行。
- 指针失效：数据库版本行的 tag 在仓库里不存在（指针指向不存在的 tag）。
- tag 指向不一致：tag 存在，但指向的提交与数据库记录的 ``commit_sha`` 不同。
- tag 被强改：同一 tag 的 reflog 里出现过多个不同提交。

修复入口统一写 ``workspace_repairs`` 审计行；是否进一步处理由运维/后续批次决定。
"""

from typing import Any, Iterable, Mapping, Optional, Sequence

from models.workspace_repairs import WorkspaceRepairs

ACTION_ORPHAN_TAG = "orphan_tag"
ACTION_DANGLING_TAG = "dangling_tag"
ACTION_TAG_DRIFT = "tag_drift"
ACTION_TAG_REWRITTEN = "tag_rewritten"
#: 恢复历史版本：记录恢复前后指针，供撤销与审计。
ACTION_RESTORE = "restore_version"
#: 丢弃手动编辑：草稿分支回到进入编辑前的提交，不在主线留残留提交。
ACTION_DISCARD_EDIT = "discard_edit"


def detect_orphan_tags(repo_tags: Iterable[str], known_tags: Iterable[str]) -> list[str]:
    """仓库里有、数据库版本行没有的 tag（孤儿提交）。"""
    return sorted(set(repo_tags) - set(known_tags))


def detect_dangling_tags(versions: Iterable[Any], repo_tags: set[str]) -> list[Any]:
    """数据库版本行声明了 tag，但仓库里没有该 tag（指针失效）。"""
    return [version for version in versions if getattr(version, "tag", None) and version.tag not in repo_tags]


def detect_tag_drift(versions: Iterable[Any], tag_shas: Mapping[str, str]) -> list[Any]:
    """tag 实际指向与数据库记录的提交不一致（含 tag 被强改后的表现）。只报告，不修。"""
    drifted = []
    for version in versions:
        tag = getattr(version, "tag", None)
        recorded = getattr(version, "commit_sha", None)
        if not tag or not recorded or tag not in tag_shas:
            continue
        if tag_shas[tag] != recorded:
            drifted.append(version)
    return drifted


def detect_tag_rewrites(tag_reflogs: Mapping[str, Sequence[str]]) -> list[str]:
    """reflog 里出现过多个不同提交的 tag（说明被强改过）。只报告，不修。"""
    return sorted(tag for tag, shas in tag_reflogs.items() if len(set(shas)) > 1)


def record_repair(
    db: Any,
    *,
    user_id: str,
    project_id: int,
    action: str,
    version_id: Optional[int] = None,
    details: Optional[str] = None,
) -> WorkspaceRepairs:
    """登记一条对账修复审计，不执行删除等破坏性动作。"""
    repair = WorkspaceRepairs(
        user_id=user_id,
        project_id=project_id,
        version_id=version_id,
        action=action,
        details=details,
    )
    db.add(repair)
    return repair
