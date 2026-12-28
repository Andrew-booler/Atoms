"""AI 调用留档表：默认只存摘要，全文按 build 开关

Revision ID: d5e6f7a8b9c0
Revises: c3e4f5a6b7d8
Create Date: 2026-12-28 20:00:00.000000

口径（ADR-0055）：
- ``ai_call_records`` 每次模型往返一行，定位字段为 user/project/build/iteration/stage；
- 输入与输出各存摘要、sha256 与原始长度；``input_full`` / ``output_full`` 默认为空，
  只有 ``APP_AI_CALL_FULL_TEXT_BUILDS`` 命中该构建时才写入脱敏后的全文；
- ``created_at`` 建索引，配合 ``APP_AI_CALL_RETENTION_DAYS`` 做按天清理。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'd5e6f7a8b9c0'
down_revision: Union[str, Sequence[str], None] = 'c3e4f5a6b7d8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'ai_call_records',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('user_id', sa.String(length=255), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=True),
        sa.Column('build_id', sa.String(length=64), nullable=True),
        sa.Column('iteration_id', sa.Integer(), nullable=True),
        sa.Column('stage', sa.String(length=32), nullable=True),
        sa.Column('provider', sa.String(length=64), nullable=True),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('duration_ms', sa.Integer(), nullable=True),
        sa.Column('prompt_tokens', sa.Integer(), nullable=True),
        sa.Column('completion_tokens', sa.Integer(), nullable=True),
        sa.Column('total_tokens', sa.Integer(), nullable=True),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('input_summary', sa.Text(), nullable=True),
        sa.Column('input_sha256', sa.String(length=64), nullable=True),
        sa.Column('input_length', sa.Integer(), nullable=True),
        sa.Column('output_summary', sa.Text(), nullable=True),
        sa.Column('output_sha256', sa.String(length=64), nullable=True),
        sa.Column('output_length', sa.Integer(), nullable=True),
        sa.Column('tool_name', sa.String(length=255), nullable=True),
        sa.Column('tool_args_summary', sa.Text(), nullable=True),
        sa.Column('full_text', sa.Boolean(), nullable=False),
        sa.Column('input_full', sa.Text(), nullable=True),
        sa.Column('output_full', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    for column in ('id', 'created_at', 'user_id', 'project_id', 'build_id'):
        op.create_index(
            op.f(f'ix_ai_call_records_{column}'),
            'ai_call_records',
            [column],
            unique=False,
        )


def downgrade() -> None:
    """Downgrade schema."""
    for column in ('build_id', 'project_id', 'user_id', 'created_at', 'id'):
        op.drop_index(op.f(f'ix_ai_call_records_{column}'), table_name='ai_call_records')
    op.drop_table('ai_call_records')
