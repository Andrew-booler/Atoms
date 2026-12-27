"""add studio_iteration_steps

Revision ID: o5j6e7f8g9h0
Revises: n4i5d6e7f8g9
Create Date: 2026-12-15

Phase 5：内部 checkpoint（可替换为 LangGraph）。
- 新增 studio_iteration_steps 记录每个 iteration 的阶段状态、重试序号与恢复数据；
- 唯一约束 (iteration_id, stage, attempt) 防止重复写入，支持按阶段查最新步骤。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "o5j6e7f8g9h0"
down_revision: Union[str, None] = "n4i5d6e7f8g9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "studio_iteration_steps",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("iteration_id", sa.Integer(), nullable=False),
        sa.Column("stage", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "iteration_id",
            "stage",
            "attempt",
            name="uq_studio_iteration_steps_iteration_stage_attempt",
        ),
    )
    op.create_index(
        "ix_studio_iteration_steps_user_id", "studio_iteration_steps", ["user_id"]
    )
    op.create_index(
        "ix_studio_iteration_steps_project_id", "studio_iteration_steps", ["project_id"]
    )
    op.create_index(
        "ix_studio_iteration_steps_iteration_id",
        "studio_iteration_steps",
        ["iteration_id"],
    )
    op.create_index(
        "ix_studio_iteration_steps_scope",
        "studio_iteration_steps",
        ["user_id", "project_id", "iteration_id", "stage"],
    )


def downgrade() -> None:
    op.drop_index("ix_studio_iteration_steps_scope", table_name="studio_iteration_steps")
    op.drop_index(
        "ix_studio_iteration_steps_iteration_id", table_name="studio_iteration_steps"
    )
    op.drop_index(
        "ix_studio_iteration_steps_project_id", table_name="studio_iteration_steps"
    )
    op.drop_index("ix_studio_iteration_steps_user_id", table_name="studio_iteration_steps")
    op.drop_table("studio_iteration_steps")
