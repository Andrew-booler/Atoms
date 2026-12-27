"""版本层写入：只有显式“存为版本”才把草稿提交打成不可变 tag。

草稿层（每次用户动作一次提交、内容未变时复用）见 ``services.snapshot``；
本模块只负责版本层：版本号按**确认顺序**递增（v1、v2…），同一 tag 永远指向
同一提交，已有 tag 不移动、不重写。
"""

from typing import Any, Dict

from core import error_codes
from core.exceptions import AppError
from services.snapshot import SnapshotService

STATUS_CREATED = "created"
STATUS_REUSED = "reused"


def tag_name(confirmed_no: int) -> str:
    """版本 tag 命名：``v<确认序号>``，与设计文档的 ``vN`` 一致。"""
    return f"v{confirmed_no}"


def save_version(snapshot: SnapshotService, version: Any, confirmed_no: int) -> Dict[str, Any]:
    """把一个版本行当前提交显式存为版本 tag，并把当前指针移到该提交。

    - 版本行没有提交 → 明确失败（不凭空打 tag）。
    - 已存过版本（行上已有 ``confirmed_no``/``tag``）→ 幂等复用，不再消耗新序号。
    - 目标 tag 已存在且指向同一提交 → 复用；指向别的提交 → 拒绝移动
      （旧 tag 原样保留，只报错不改写），确认序号顺延到未被占用的名字。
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

    existing_no = getattr(version, "confirmed_no", None)
    if existing_no:
        return _stamp(snapshot, version, int(existing_no), commit_sha)

    number = max(1, int(confirmed_no))
    # 旧口径遗留的 tag 可能占用目标名字：顺延到未占用的序号，绝不移动旧 tag。
    for _ in range(1000):
        tag = tag_name(number)
        if not snapshot.tag_exists(tag):
            break
        if snapshot.tag_sha(tag) == commit_sha:
            snapshot.move_current_ref(commit_sha)
            return {
                "tag": tag,
                "commit_sha": commit_sha,
                "status": STATUS_REUSED,
                "confirmed_no": number,
            }
        number += 1
    else:  # pragma: no cover - 1000 个连续 tag 名都被占用属异常环境
        raise AppError(error_codes.ARTIFACT_TAG_IMMUTABLE, details={"tag": tag_name(number)})

    tag = tag_name(number)
    snapshot.create_tag(tag)
    snapshot.move_current_ref(commit_sha)
    return {
        "tag": tag,
        "commit_sha": commit_sha,
        "status": STATUS_CREATED,
        "confirmed_no": number,
    }


def _stamp(
    snapshot: SnapshotService, version: Any, confirmed_no: int, commit_sha: str
) -> Dict[str, Any]:
    """已存为版本的行：tag 必须存在且指向行内提交，否则拒绝（不重写 tag）。"""
    tag = getattr(version, "tag", None) or tag_name(confirmed_no)
    if snapshot.tag_exists(tag):
        if snapshot.tag_sha(tag) != commit_sha:
            raise AppError(error_codes.ARTIFACT_TAG_IMMUTABLE, details={"tag": tag})
        status = STATUS_REUSED
    else:
        snapshot.create_tag(tag)
        status = STATUS_CREATED
    snapshot.move_current_ref(commit_sha)
    return {
        "tag": tag,
        "commit_sha": commit_sha,
        "status": status,
        "confirmed_no": confirmed_no,
    }
