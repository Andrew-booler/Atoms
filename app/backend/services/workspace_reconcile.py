"""仓库与数据库对账：只做检测与最小修复（登记审计），不自动删除。

覆盖两类不一致：
- 孤儿提交：仓库里有 tag，但数据库没有对应版本行。
- 指针失效：数据库版本行的 tag 在仓库里不存在（指针指向不存在的 tag）。

修复入口统一写 ``workspace_repairs`` 审计行；是否进一步处理由运维/后续批次决定。
"""

from typing import Any, Iterable, Optional

from models.workspace_repairs import WorkspaceRepairs

ACTION_ORPHAN_TAG = "orphan_tag"
ACTION_DANGLING_TAG = "dangling_tag"


def detect_orphan_tags(repo_tags: Iterable[str], known_tags: Iterable[str]) -> list[str]:
    """仓库里有、数据库版本行没有的 tag（孤儿提交）。"""
    return sorted(set(repo_tags) - set(known_tags))


def detect_dangling_tags(versions: Iterable[Any], repo_tags: set[str]) -> list[Any]:
    """数据库版本行声明了 tag，但仓库里没有该 tag（指针失效）。"""
    return [version for version in versions if getattr(version, "tag", None) and version.tag not in repo_tags]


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
