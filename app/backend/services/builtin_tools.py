"""Phase 6/7 内置工具集（只读、无外部网络调用）。

四个工具都按 user_id + project_id 查询，供 Agent 与发布前检查使用：
- ``project_overview``：项目摘要、已存为版本数与未确认草稿数；
- ``version_history``：最近版本/草稿列表（逐条标注类型）；
- ``artifact_digest``：当前产物的大小、短哈希与结构指标（不返回 HTML 正文）；
- ``security_scan``：对当前产物做 XSS/外链/密钥扫描，返回结构化门禁报告。
"""
import hashlib
from typing import Any

from pydantic import Field
from sqlalchemy import func, or_, select

from core import error_codes
from core.exceptions import NotFoundError
from models.projects import Projects
from models.studio_versions import Studio_versions
from services import security_scan, version_detail
from services.tool_executor import ARTIFACT_READ, PROJECT_READ, ToolContext
from services.tool_registry import TOOL_SOURCE_BUILTIN, ToolInput, ToolSpec, register_tool


class EmptyInput(ToolInput):
    pass


class VersionHistoryInput(ToolInput):
    limit: int = Field(default=5, ge=1, le=20)


async def _load_owned_project(ctx: ToolContext) -> Projects:
    project = await ctx.db.scalar(
        select(Projects).where(Projects.id == ctx.project_id, Projects.user_id == ctx.user_id)
    )
    if project is None:
        raise NotFoundError(error_codes.RESOURCE_NOT_FOUND)
    return project


async def _load_current_version(ctx: ToolContext, project: Projects) -> Studio_versions | None:
    """按 current_version（版本序号）取当前产物；无当前版本时返回 None。"""
    if not project.current_version:
        return None
    return await ctx.db.scalar(
        select(Studio_versions).where(
            Studio_versions.internal_version_no == project.current_version,
            Studio_versions.user_id == ctx.user_id,
            Studio_versions.project_id == ctx.project_id,
        )
    )


async def project_overview(ctx: ToolContext, _payload: EmptyInput) -> dict:
    project = await _load_owned_project(ctx)
    #: 版本只认已显式“存为版本”（有 tag）的记录；未确认草稿单列，不混成一个数字。
    saved_version_count = await ctx.db.scalar(
        select(func.count(Studio_versions.id)).where(
            Studio_versions.project_id == project.id,
            Studio_versions.user_id == ctx.user_id,
            Studio_versions.tag.is_not(None),
        )
    )
    draft_count = await ctx.db.scalar(
        select(func.count(Studio_versions.id)).where(
            Studio_versions.project_id == project.id,
            Studio_versions.user_id == ctx.user_id,
            Studio_versions.tag.is_(None),
            # 显式丢弃的编辑不再计入未确认草稿。
            or_(
                Studio_versions.snapshot_state.is_(None),
                Studio_versions.snapshot_state != "discarded",
            ),
        )
    )
    current = await _load_current_version(ctx, project)
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description or "",
        "status": project.status or "draft",
        #: 只给版本 tag；当前指向草稿（未存为版本）时为空。
        "current_version_tag": current.tag if current is not None else None,
        #: 工作区当前实际内容的类型：version=已确认版本，draft=未确认草稿，none=无内容。
        #: Agent 据此判断页面是否停在最后一次确认，而不是把草稿误当版本。
        "current_version_kind": (
            "version" if current is not None and current.tag else
            "draft" if current is not None else "none"
        ),
        "saved_version_count": int(saved_version_count or 0),
        "draft_count": int(draft_count or 0),
    }


async def version_history(ctx: ToolContext, payload: VersionHistoryInput) -> dict:
    await _load_owned_project(ctx)
    rows = (
        await ctx.db.execute(
            select(Studio_versions)
            .where(
                Studio_versions.project_id == ctx.project_id,
                Studio_versions.user_id == ctx.user_id,
                # 显式丢弃的草稿不再出现在历史里（版本不受影响）。
                or_(
                    Studio_versions.snapshot_state.is_(None),
                    Studio_versions.snapshot_state != "discarded",
                ),
            )
            .order_by(Studio_versions.internal_version_no.desc())
            .limit(payload.limit)
        )
    ).scalars().all()
    return {
        "limit": payload.limit,
        "versions": [
            {
                "id": row.id,
                #: 版本标识只给 tag；为空表示仍是草稿。
                "tag": row.tag,
                #: 逐条标注类型，避免把草稿混进版本计数：version / draft。
                "kind": "version" if row.tag else "draft",
                "change_kind": row.change_kind,
                "label": row.label or "",
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
    }


async def artifact_digest(ctx: ToolContext, _payload: EmptyInput) -> dict:
    project = await _load_owned_project(ctx)
    row = await _load_current_version(ctx, project)
    if row is None:
        return {"available": False}
    # 2.0：正文以 Git 仓库为权威，从该版本 tag 读回入口文件（数据库不存正文）。
    html = version_detail.read_version_artifact(row)
    if html is None:
        return {"available": False}
    encoded = html.encode("utf-8")
    lowered = html.lower()
    return {
        "available": True,
        #: 版本标识只给 tag；为空表示当前内容是草稿。
        "version_tag": row.tag,
        "bytes": len(encoded),
        "sha256_16": hashlib.sha256(encoded).hexdigest()[:16],
        "has_doctype": lowered.lstrip().startswith("<!doctype"),
        "headings": lowered.count("<h1") + lowered.count("<h2") + lowered.count("<h3"),
    }


async def security_scan_artifact(ctx: ToolContext, _payload: EmptyInput) -> dict[str, Any]:
    """扫描当前版本 HTML，输出结构化发现与是否阻断发布。"""
    project = await _load_owned_project(ctx)
    row = await _load_current_version(ctx, project)
    if row is None:
        return {"available": False}
    # 2.0：正文以 Git 仓库为权威，从该版本 tag 读回入口文件（数据库不存正文）。
    html = version_detail.read_version_artifact(row)
    if html is None:
        return {"available": False}
    report = security_scan.scan_artifact(html, source=f"version:{row.tag or 'draft'}")
    report.update(
        {
            "available": True,
            #: 版本标识只给 tag；为空表示当前内容是草稿。
            "version_tag": row.tag,
            "bytes": len(html.encode("utf-8")),
        }
    )
    return report


_BUILTIN_SPECS = (
    ToolSpec(
        name="project_overview",
        description="读取当前项目的名称、状态、已存为版本数与未确认草稿数。",
        source=TOOL_SOURCE_BUILTIN,
        permission=PROJECT_READ,
        project_scoped=True,
        input_model=EmptyInput,
        handler=project_overview,
    ),
    ToolSpec(
        name="version_history",
        description="读取当前项目最近的版本记录（只读）。",
        source=TOOL_SOURCE_BUILTIN,
        permission=PROJECT_READ,
        project_scoped=True,
        input_model=VersionHistoryInput,
        handler=version_history,
    ),
    ToolSpec(
        name="artifact_digest",
        description="读取当前版本产物的大小、短哈希与结构指标，不返回 HTML 正文。",
        source=TOOL_SOURCE_BUILTIN,
        permission=ARTIFACT_READ,
        project_scoped=True,
        input_model=EmptyInput,
        handler=artifact_digest,
    ),
    ToolSpec(
        name="security_scan",
        description="扫描当前版本产物的 XSS、外链、内联脚本与硬编码密钥，返回门禁报告。",
        source=TOOL_SOURCE_BUILTIN,
        permission=ARTIFACT_READ,
        project_scoped=True,
        input_model=EmptyInput,
        handler=security_scan_artifact,
    ),
)


def register_builtin_tools() -> None:
    """幂等注册：测试或热重载重复导入时不会因重名失败。"""
    for spec in _BUILTIN_SPECS:
        try:
            register_tool(spec)
        except ValueError:
            # 同名工具已存在时保持首个注册结果，避免重复导入报错。
            continue


register_builtin_tools()
