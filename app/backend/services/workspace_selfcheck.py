"""启动自检：仓库与数据库只读对账，只记审计不阻断启动、不自动修。

检测四类不一致（与 ``services.workspace_reconcile`` 的纯函数一致）：
孤儿 tag、指针失效、tag 指向与记录不一致、tag 被强改。
启动时由 ``main.lifespan`` 调用一次；也提供项目级手动触发入口
（``POST /projects/{project_id}/workspace/reconcile``）。
"""

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from sqlalchemy import select

from core.exceptions import AppError
from core.workspace import project_repo_dir, resolve_artifact_root
from models.projects import Projects
from models.studio_versions import Studio_versions
from models.workspace_repairs import WorkspaceRepairs
from services import workspace_reconcile
from services.snapshot import SnapshotService

logger = logging.getLogger(__name__)

#: 最近一次启动自检摘要；测试据此证明“启动时确实执行过”。
LAST_RUN: Optional[dict] = None


async def _existing_audit_keys(db: Any, *, user_id: str, project_id: int) -> set[tuple]:
    rows = (
        await db.execute(
            select(
                WorkspaceRepairs.action,
                WorkspaceRepairs.version_id,
                WorkspaceRepairs.details,
            ).where(
                WorkspaceRepairs.user_id == user_id,
                WorkspaceRepairs.project_id == project_id,
            )
        )
    ).all()
    return {(action, version_id, details) for action, version_id, details in rows}


async def reconcile_project(
    db: Any,
    *,
    snapshot: SnapshotService,
    versions: Iterable[Any],
    user_id: str,
    project_id: int,
) -> dict[str, Any]:
    """对单个项目做一次对账：返回报告，并把新发现写入 ``workspace_repairs`` 审计。

    同一发现（动作+版本+详情）只登记一次，重复启动不会堆叠重复审计行；
    整个过程不改 tag、不改提交、不删任何东西。
    """
    versions = list(versions)
    tags = snapshot.list_tags()
    tag_shas: dict[str, str] = {}
    for tag in tags:
        try:
            tag_shas[tag] = snapshot.tag_sha(tag)
        except AppError:
            continue
    reflogs = {tag: snapshot.tag_reflog(tag) for tag in tags}

    orphans = workspace_reconcile.detect_orphan_tags(
        tags, [version.tag for version in versions if getattr(version, "tag", None)]
    )
    dangling = workspace_reconcile.detect_dangling_tags(versions, set(tags))
    drift = workspace_reconcile.detect_tag_drift(versions, tag_shas)
    rewritten = workspace_reconcile.detect_tag_rewrites(reflogs)

    known = await _existing_audit_keys(db, user_id=user_id, project_id=project_id)
    audited = 0

    def audit(action: str, version_id: Optional[int], payload: dict[str, Any]) -> None:
        nonlocal audited
        details = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        key = (action, version_id, details)
        if key in known:
            return
        known.add(key)
        workspace_reconcile.record_repair(
            db,
            user_id=user_id,
            project_id=project_id,
            action=action,
            version_id=version_id,
            details=details,
        )
        audited += 1

    for tag in orphans:
        audit(workspace_reconcile.ACTION_ORPHAN_TAG, None, {"tag": tag})
    for version in dangling:
        audit(
            workspace_reconcile.ACTION_DANGLING_TAG,
            getattr(version, "id", None),
            {"tag": version.tag},
        )
    for version in drift:
        audit(
            workspace_reconcile.ACTION_TAG_DRIFT,
            getattr(version, "id", None),
            {
                "tag": version.tag,
                "recorded": version.commit_sha,
                "actual": tag_shas.get(version.tag),
            },
        )
    for tag in rewritten:
        audit(
            workspace_reconcile.ACTION_TAG_REWRITTEN,
            None,
            {"tag": tag, "shas": reflogs.get(tag, [])},
        )

    return {
        "tags_checked": len(tags),
        "orphan_tags": orphans,
        "dangling_version_ids": [getattr(version, "id", None) for version in dangling],
        "tag_drift_version_ids": [getattr(version, "id", None) for version in drift],
        "tag_rewritten": rewritten,
        "audited": audited,
        "issues": len(orphans) + len(dangling) + len(drift) + len(rewritten),
    }


async def run_startup_selfcheck(
    session_factory: Callable[[], Any],
    artifact_root: Optional[Path] = None,
) -> dict[str, Any]:
    """启动自检：逐个项目跑一次对账，任何异常只记录不抛出（不阻断启动）。"""
    global LAST_RUN
    summary: dict[str, Any] = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "projects": 0,
        "checked_projects": 0,
        "issues": 0,
        "audits": 0,
        "errors": 0,
    }
    try:
        root = artifact_root or resolve_artifact_root()
        async with session_factory() as session:
            rows = (
                await session.execute(
                    select(Projects.id, Projects.user_id).order_by(Projects.id)
                )
            ).all()
            summary["projects"] = len(rows)
            for project_id, user_id in rows:
                repo = project_repo_dir(root, user_id, int(project_id))
                if not (repo / ".git").exists():
                    continue
                versions = (
                    await session.execute(
                        select(Studio_versions).where(
                            Studio_versions.project_id == int(project_id),
                            Studio_versions.user_id == user_id,
                        )
                    )
                ).scalars().all()
                try:
                    result = await reconcile_project(
                        session,
                        snapshot=SnapshotService(repo),
                        versions=versions,
                        user_id=user_id,
                        project_id=int(project_id),
                    )
                except Exception as exc:  # noqa: BLE001 - 单项目失败不影响其它项目与启动
                    summary["errors"] += 1
                    logger.warning("项目 %s 启动对账失败：%s", project_id, exc)
                    continue
                summary["checked_projects"] += 1
                summary["issues"] += result["issues"]
                summary["audits"] += result["audited"]
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - 生产启动绝不能被对账拖垮
        summary["errors"] += 1
        summary["skipped_reason"] = type(exc).__name__
        logger.warning("启动对账自检跳过：%s", exc)
    summary["finished_at"] = datetime.now(timezone.utc).isoformat()
    LAST_RUN = summary
    logger.info("启动对账自检完成：%s", summary)
    return summary
