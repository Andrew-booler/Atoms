"""Phase 18：Iteration（变更单）语义层。

一次「提出新需求 / 修改意见 / 手动编辑」对应一条 Iteration，持久化需求原文、
修改意见、计划与 Outline JSON、父版本与结果版本、摘要、功能快照与上下文清单。
所有查询必须同时带 ``user_id + project_id``，越权与不存在统一按 404 处理。
"""
import json
from datetime import datetime as PyDateTime
from typing import Any, Optional

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base

CHANGE_KIND_INITIAL = "initial"
CHANGE_KIND_REVISION = "revision"
CHANGE_KIND_FEATURE = "feature"
CHANGE_KIND_MANUAL_EDIT = "manual_edit"

CHANGE_KINDS = frozenset(
    {
        CHANGE_KIND_INITIAL,
        CHANGE_KIND_REVISION,
        CHANGE_KIND_FEATURE,
        CHANGE_KIND_MANUAL_EDIT,
    }
)

GENERATION_MODE_FULL = "full"
GENERATION_MODE_OUTLINE_PATCH = "outline_patch"
GENERATION_MODE_SECTION_PATCH = "section_patch"
GENERATION_MODE_FALLBACK = "fallback"
GENERATION_MODES = frozenset(
    {
        GENERATION_MODE_FULL,
        GENERATION_MODE_OUTLINE_PATCH,
        GENERATION_MODE_SECTION_PATCH,
        GENERATION_MODE_FALLBACK,
    }
)


def dumps_json(value: Optional[Any]) -> Optional[str]:
    """把 dict/list 序列化为 JSON 文本；None 原样返回，空值不写库。"""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def loads_json(raw: Optional[str]) -> Optional[Any]:
    """读取 JSON 文本；空值与损坏内容返回 None，避免旧数据阻断查询。"""
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


class StudioIteration(Base):
    __tablename__ = "studio_iterations"
    __table_args__ = (
        UniqueConstraint(
            "user_id", "project_id", "iteration_no", name="uq_studio_iterations_user_project_no"
        ),
        {"extend_existing": True},
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    #: 同一用户同一项目内递增，用于稳定排序与版本追溯。
    iteration_no: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 变更类型：initial / revision / feature / manual_edit。
    change_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    #: 生成方式：full / outline_patch / section_patch / fallback。
    generation_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="full")
    #: 需求原文或修改意见原文，保留用户输入，不做改写。
    requirement: Mapped[str] = mapped_column(Text, nullable=False, default="")
    revision_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    plan_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    outline_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parent_version_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    result_version_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    context_manifest: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    feature_snapshot: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(
        DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now
    )

    def plan_payload(self) -> Optional[Any]:
        return loads_json(self.plan_json)

    def outline_payload(self) -> Optional[Any]:
        return loads_json(self.outline_json)

    def context_manifest_dict(self) -> Optional[Any]:
        return loads_json(self.context_manifest)

    def feature_snapshot_payload(self) -> Optional[Any]:
        return loads_json(self.feature_snapshot)
