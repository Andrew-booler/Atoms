"""add iterations and extend studio versions

Revision ID: m3h4c5d6e7f8
Revises: l2g3b4c5d6e7
Create Date: 2026-12-11

Phase 18 批次 1：
- 新增 studio_iterations（变更单），持久化需求原文、修改意见、计划/Outline JSON、
  父版本/结果版本、摘要、context_manifest 与 feature_snapshot；
- 扩展 studio_versions，记录 iteration_id、parent_version_id、outline_json、
  revision_note、feature_snapshot 与 generation_mode。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "m3h4c5d6e7f8"
down_revision: Union[str, None] = "l2g3b4c5d6e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "studio_iterations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("iteration_no", sa.Integer(), nullable=False),
        sa.Column("generation_mode", sa.String(length=16), nullable=False),
        sa.Column("requirement", sa.Text(), nullable=False),
        sa.Column("revision_note", sa.Text(), nullable=True),
        sa.Column("plan_json", sa.Text(), nullable=True),
        sa.Column("outline_json", sa.Text(), nullable=True),
        sa.Column("parent_version_id", sa.Integer(), nullable=True),
        sa.Column("result_version_id", sa.Integer(), nullable=True),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("context_manifest", sa.Text(), nullable=True),
        sa.Column("feature_snapshot", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "project_id", "iteration_no", name="uq_studio_iterations_user_project_no"
        ),
    )
    op.create_index(op.f("ix_studio_iterations_id"), "studio_iterations", ["id"], unique=False)
    op.create_index(op.f("ix_studio_iterations_user_id"), "studio_iterations", ["user_id"], unique=False)
    op.create_index(op.f("ix_studio_iterations_project_id"), "studio_iterations", ["project_id"], unique=False)
    op.create_index(
        op.f("ix_studio_iterations_parent_version_id"),
        "studio_iterations",
        ["parent_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_studio_iterations_result_version_id"),
        "studio_iterations",
        ["result_version_id"],
        unique=False,
    )

    op.add_column("studio_versions", sa.Column("iteration_id", sa.Integer(), nullable=True))
    op.add_column("studio_versions", sa.Column("parent_version_id", sa.Integer(), nullable=True))
    op.add_column("studio_versions", sa.Column("outline_json", sa.Text(), nullable=True))
    op.add_column("studio_versions", sa.Column("revision_note", sa.Text(), nullable=True))
    op.add_column("studio_versions", sa.Column("feature_snapshot", sa.Text(), nullable=True))
    op.add_column("studio_versions", sa.Column("generation_mode", sa.String(length=16), nullable=True))
    op.create_index(op.f("ix_studio_versions_iteration_id"), "studio_versions", ["iteration_id"], unique=False)
    op.create_index(
        op.f("ix_studio_versions_parent_version_id"),
        "studio_versions",
        ["parent_version_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_studio_versions_parent_version_id"), table_name="studio_versions")
    op.drop_index(op.f("ix_studio_versions_iteration_id"), table_name="studio_versions")
    op.drop_column("studio_versions", "generation_mode")
    op.drop_column("studio_versions", "feature_snapshot")
    op.drop_column("studio_versions", "revision_note")
    op.drop_column("studio_versions", "outline_json")
    op.drop_column("studio_versions", "parent_version_id")
    op.drop_column("studio_versions", "iteration_id")

    op.drop_index(op.f("ix_studio_iterations_result_version_id"), table_name="studio_iterations")
    op.drop_index(op.f("ix_studio_iterations_parent_version_id"), table_name="studio_iterations")
    op.drop_index(op.f("ix_studio_iterations_project_id"), table_name="studio_iterations")
    op.drop_index(op.f("ix_studio_iterations_user_id"), table_name="studio_iterations")
    op.drop_index(op.f("ix_studio_iterations_id"), table_name="studio_iterations")
    op.drop_table("studio_iterations")
