"""add tool_confirmations

Revision ID: q7l8m9n0a1b2
Revises: p6k7l8m9n0a
Create Date: 2026-12-15

Phase 6 第八块：写工具确认记录。
- 新增 tool_confirmations：模型请求写工具时只落一条 pending 记录，approve 后才执行；
- 唯一约束 (user_id, request_key) 保证同一请求同一参数幂等，不重复建记录；
- 参数与执行结果均以密文落库，摘要单独存储供接口返回。
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "q7l8m9n0a1b2"
down_revision: Union[str, None] = "p6k7l8m9n0a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tool_confirmations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=True),
        sa.Column("iteration_id", sa.Integer(), nullable=True),
        sa.Column("run_id", sa.String(length=64), nullable=True),
        sa.Column("request_key", sa.String(length=255), nullable=False),
        sa.Column("alias", sa.String(length=80), nullable=False),
        sa.Column("server", sa.String(length=64), nullable=False),
        sa.Column("tool", sa.String(length=80), nullable=False),
        sa.Column("params_cipher", sa.Text(), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("risk", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("result_cipher", sa.Text(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "request_key", name="uq_tool_confirmations_user_request"),
    )
    op.create_index("ix_tool_confirmations_user_status", "tool_confirmations", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_tool_confirmations_user_status", table_name="tool_confirmations")
    op.drop_table("tool_confirmations")
