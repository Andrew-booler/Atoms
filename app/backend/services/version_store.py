"""版本层写入：只有显式“存为版本”才把草稿提交打成不可变 tag。

草稿层（每次用户动作一次提交、内容未变时复用）见 ``services.snapshot``；
本模块只负责版本层：同一 tag 永远指向同一提交，已有 tag 不移动、不重写。
"""

from typing import Any, Dict

from core import error_codes
from core.exceptions import AppError
from services.snapshot import SnapshotService

STATUS_CREATED = "created"
STATUS_REUSED = "reused"


def tag_name(version_no: int) -> str:
    """版本 tag 命名：``v<版本号>``，与设计文档的 ``vN`` 一致。"""
    return f"v{version_no}"


def save_version(snapshot: SnapshotService, version: Any) -> Dict[str, Any]:
    """把一个版本行当前提交显式存为版本 tag，并把当前指针移到该提交。

    - 版本行没有提交 → 明确失败（不凭空打 tag）。
    - tag 已存在且指向同一提交 → 幂等复用，返回 ``reused``，不产生新提交。
    - tag 已存在但指向别的提交 → 拒绝移动（旧 tag 原样保留，只报错不改写）。
    """
    commit_sha = getattr(version, "commit_sha", None)
    if not commit_sha:
        raise AppError(
            error_codes.ARTIFACT_SNAPSHOT_MISSING,
            details={
                "reason": "version_has_no_commit",
                "version_id": getattr(version, "id", None),
            },
        )
    tag = getattr(version, "tag", None) or tag_name(version.version_no)
    if snapshot.tag_exists(tag):
        if snapshot.tag_sha(tag) != commit_sha:
            raise AppError(error_codes.ARTIFACT_TAG_IMMUTABLE, details={"tag": tag})
        status = STATUS_REUSED
    else:
        snapshot.create_tag(tag)
        status = STATUS_CREATED
    snapshot.move_current_ref(commit_sha)
    return {"tag": tag, "commit_sha": commit_sha, "status": status}
