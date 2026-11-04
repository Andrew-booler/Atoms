"""add duration_ms and widen handoff status

Revision ID: i9d0e1f2a3b4
Revises: h8c9d0e1f2a3
Create Date: 2026-11-04 11:00:00.000000

Phase 5 ③：交接记录需要记录每次阶段调用的耗时（毫秒），并且审批状态
``awaiting_approval`` 超过 h8c 建表时的 16 字符上限，因此同批加宽到 32。
单独拆一个迁移，避免改动已在数据库执行过的 h8c9d0e1f2a3。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = 'i9d0e1f2a3b4'
down_revision: Union[str, Sequence[str], None] = 'h8c9d0e1f2a3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('agent_handoffs', sa.Column('duration_ms', sa.Integer(), nullable=True))
    op.alter_column(
        'agent_handoffs',
        'status',
        existing_type=sa.String(length=16),
        type_=sa.String(length=32),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        'agent_handoffs',
        'status',
        existing_type=sa.String(length=32),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.drop_column('agent_handoffs', 'duration_ms')
