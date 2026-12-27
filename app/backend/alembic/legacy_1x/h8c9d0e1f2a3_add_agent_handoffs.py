"""add agent handoffs for multi-agent collaboration

Revision ID: h8c9d0e1f2a3
Revises: g7b8c9d0e1f2
Create Date: 2026-11-04 10:10:00.000000

Phase 5 角色交接记录：按 (user_id, project_id, run_id) 归属，seq 在 run 内递增；
只存角色/阶段/状态与产物摘要，不改变既有 message/version/event 表。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'h8c9d0e1f2a3'
down_revision: Union[str, Sequence[str], None] = 'g7b8c9d0e1f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'agent_handoffs',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.String(), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('run_id', sa.String(length=64), nullable=False),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('from_role', sa.String(length=32), nullable=True),
        sa.Column('to_role', sa.String(length=32), nullable=True),
        sa.Column('stage', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=16), nullable=False),
        sa.Column('payload', sa.Text(), nullable=True),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_id', 'seq', name='uq_agent_handoffs_run_seq'),
    )
    op.create_index('ix_agent_handoffs_user_id', 'agent_handoffs', ['user_id'])
    op.create_index('ix_agent_handoffs_project_id', 'agent_handoffs', ['project_id'])
    op.create_index('ix_agent_handoffs_run_id', 'agent_handoffs', ['run_id'])


def downgrade() -> None:
    op.drop_index('ix_agent_handoffs_run_id', table_name='agent_handoffs')
    op.drop_index('ix_agent_handoffs_project_id', table_name='agent_handoffs')
    op.drop_index('ix_agent_handoffs_user_id', table_name='agent_handoffs')
    op.drop_table('agent_handoffs')
