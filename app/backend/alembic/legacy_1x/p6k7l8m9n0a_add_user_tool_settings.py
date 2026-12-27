"""add user_tool_settings

Revision ID: p6k7l8m9n0a
Revises: o5j6e7f8g9h0
Create Date: 2026-12-15

Phase 6 第四块：用户级工具开关。
- 新增 user_tool_settings 记录用户显式关闭的工具；
- 唯一约束 (user_id, tool_key) 保证每个用户每个工具最多一条覆盖记录；
- 默认继承部署级配置，表内无记录即视为启用。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "p6k7l8m9n0a"
down_revision: Union[str, None] = "o5j6e7f8g9h0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_tool_settings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("tool_key", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "user_id", "tool_key", name="uq_user_tool_settings_user_tool"
        ),
    )
    op.create_index(
        "ix_user_tool_settings_user_id", "user_tool_settings", ["user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_user_tool_settings_user_id", table_name="user_tool_settings")
    op.drop_table("user_tool_settings")
