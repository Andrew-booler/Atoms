from datetime import datetime as PyDateTime
from typing import Optional

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from core.database import Base


class Studio_versions(Base):
    __tablename__ = "studio_versions"
    __table_args__ = {"extend_existing": True}

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True, nullable=False)
    user_id: Mapped[str] = mapped_column(String, index=True, nullable=False)
    project_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)
    #: 内部草稿行号（动作序），只用于排序与上一版判定；不对外展示、不写进用户文案。
    internal_version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    #: 2.0：确认序（1..N），由“存为版本”分配，用于派生不可变 tag `v<confirmed_no>`；
    #: 对外的版本标识只认 tag，确认序本身不出现在接口响应与错误信息里。
    confirmed_no: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    label: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    plan_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # 2.0：产物正文存于 Git 仓库，数据库只存目录、指针与审计元数据（不存 artifact_html）。
    commit_sha: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    tag: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    tree_digest: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    snapshot_bytes: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    entry_path: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    snapshot_state: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    snapshot_reused: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    content_sha256: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    #: 手动编辑安全扫描审计（warn 模式只记录不阻断）：JSON 含 mode/blocked/warnings。
    manual_edit_security_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Phase 18：版本与变更单、父版本及生成语义的关联字段（旧版本可为空）。
    iteration_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    parent_version_id: Mapped[Optional[int]] = mapped_column(Integer, index=True, nullable=True)
    outline_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    revision_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    feature_snapshot: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Phase 18：变更类型（initial/revision/feature/manual_edit）与生成方式（full/...）。
    change_kind: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    generation_mode: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    #: Phase 19：最近一次行为验收结论（passed/failed/unverified/not_applicable）。
    #: 为空表示该版本产生时验收未启用或尚未验收。
    acceptance_status: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    created_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now)
    updated_at: Mapped[Optional[PyDateTime]] = mapped_column(DateTime(timezone=True), default=PyDateTime.now, onupdate=PyDateTime.now)