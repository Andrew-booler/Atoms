"""Phase 6 最小可用内置工具集（只读、无外部网络调用）。

三个工具都按 user_id + project_id 查询，供 Agent 在生成前后获取项目上下文：
- ``project_overview``：项目摘要与版本数量；
- ``version_history``：最近版本列表；
- ``artifact_digest``：当前产物的大小、短哈希与结构指标（不返回 HTML 正文）。
"""
import hashlib

from pydantic import Field
from sqlalchemy import func, select

from core import error_codes
from core.exceptions import NotFoundError
from models.projects import Projects
from models.studio_versions import Studio_versions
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


async def project_overview(ctx: ToolContext, _payload: EmptyInput) -> dict:
    project = await _load_owned_project(ctx)
    version_count = await ctx.db.scalar(
        select(func.count(Studio_versions.id)).where(
            Studio_versions.project_id == project.id,
            Studio_versions.user_id == ctx.user_id,
        )
    )
    return {
        "id": project.id,
        "name": project.name,
        "description": project.description or "",
        "status": project.status or "draft",
        "current_version": project.current_version,
        "version_count": int(version_count or 0),
    }


async def version_history(ctx: ToolContext, payload: VersionHistoryInput) -> dict:
    await _load_owned_project(ctx)
    rows = (
        await ctx.db.execute(
            select(Studio_versions)
            .where(
                Studio_versions.project_id == ctx.project_id,
                Studio_versions.user_id == ctx.user_id,
            )
            .order_by(Studio_versions.version_no.desc())
            .limit(payload.limit)
        )
    ).scalars().all()
    return {
        "limit": payload.limit,
        "versions": [
            {
                "id": row.id,
                "version_no": row.version_no,
                "label": row.label or "",
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in rows
        ],
    }


async def artifact_digest(ctx: ToolContext, _payload: EmptyInput) -> dict:
    project = await _load_owned_project(ctx)
    if not project.current_version:
        return {"available": False}
    row = await ctx.db.scalar(
        select(Studio_versions).where(
            Studio_versions.version_no == project.current_version,
            Studio_versions.user_id == ctx.user_id,
            Studio_versions.project_id == ctx.project_id,
        )
    )
    if row is None:
        return {"available": False}
    html = row.artifact_html or ""
    encoded = html.encode("utf-8")
    lowered = html.lower()
    return {
        "available": True,
        "version_no": row.version_no,
        "bytes": len(encoded),
        "sha256_16": hashlib.sha256(encoded).hexdigest()[:16],
        "has_doctype": lowered.lstrip().startswith("<!doctype"),
        "headings": lowered.count("<h1") + lowered.count("<h2") + lowered.count("<h3"),
    }


_BUILTIN_SPECS = (
    ToolSpec(
        name="project_overview",
        description="读取当前项目的名称、状态与版本数量。",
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
