"""N2 手动编辑：契约变更审计、安全扫描审计与确认动作列宽

Revision ID: c3e4f5a6b7d8
Revises: a72d5e4c1b08
Create Date: 2026-12-28 15:00:00.000000

口径（N2）：
- ``studio_contract_revisions`` 记录每次契约变更（谁、何时、改了什么、来源）；
- ``studio_versions.manual_edit_security_json`` 记录手动编辑安全扫描结果（默认 warn）；
- ``acceptance_decisions.action`` 扩展到 32，容纳 ``confirm_unverified``。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c3e4f5a6b7d8'
down_revision: Union[str, Sequence[str], None] = 'a72d5e4c1b08'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'studio_contract_revisions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('user_id', sa.String(length=255), nullable=False),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=True),
        sa.Column('iteration_id', sa.Integer(), nullable=True),
        sa.Column('source', sa.String(length=16), nullable=False),
        sa.Column('actor', sa.String(length=16), nullable=False),
        sa.Column('changes_json', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_studio_contract_revisions_id'),
        'studio_contract_revisions',
        ['id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_studio_contract_revisions_project_id'),
        'studio_contract_revisions',
        ['project_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_studio_contract_revisions_user_id'),
        'studio_contract_revisions',
        ['user_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_studio_contract_revisions_version_id'),
        'studio_contract_revisions',
        ['version_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_studio_contract_revisions_iteration_id'),
        'studio_contract_revisions',
        ['iteration_id'],
        unique=False,
    )
    op.add_column(
        'studio_versions',
        sa.Column('manual_edit_security_json', sa.Text(), nullable=True),
    )
    op.alter_column(
        'acceptance_decisions',
        'action',
        existing_type=sa.String(length=16),
        type_=sa.String(length=32),
        existing_nullable=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column(
        'acceptance_decisions',
        'action',
        existing_type=sa.String(length=32),
        type_=sa.String(length=16),
        existing_nullable=False,
    )
    op.drop_column('studio_versions', 'manual_edit_security_json')
    op.drop_index(
        op.f('ix_studio_contract_revisions_iteration_id'),
        table_name='studio_contract_revisions',
    )
    op.drop_index(
        op.f('ix_studio_contract_revisions_version_id'),
        table_name='studio_contract_revisions',
    )
    op.drop_index(
        op.f('ix_studio_contract_revisions_user_id'),
        table_name='studio_contract_revisions',
    )
    op.drop_index(
        op.f('ix_studio_contract_revisions_project_id'),
        table_name='studio_contract_revisions',
    )
    op.drop_index(
        op.f('ix_studio_contract_revisions_id'),
        table_name='studio_contract_revisions',
    )
    op.drop_table('studio_contract_revisions')
