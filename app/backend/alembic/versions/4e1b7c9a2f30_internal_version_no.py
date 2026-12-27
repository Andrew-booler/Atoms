"""版本行号改为 internal_version_no：只作草稿行号，不再作为用户可见版本号

Revision ID: 4e1b7c9a2f30
Revises: 9c4f0a7b2d18
Create Date: 2026-12-28 10:00:00.000000

口径（N1）：用户可见版本标识只认显式“存为版本”打出的 tag（``v1``、``v5``）；
``internal_version_no`` 仅是草稿行的动作序，用于内部排序与上一版判定，不对外
展示、不写进用户可见文案与错误详情。列改名保留原值与 NOT NULL 约束，不做
数值重排；``confirmed_no`` 仍是确认序，tag 由其派生。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '4e1b7c9a2f30'
down_revision: Union[str, Sequence[str], None] = '9c4f0a7b2d18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        'studio_versions',
        'version_no',
        new_column_name='internal_version_no',
        existing_type=sa.Integer(),
        existing_nullable=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.alter_column(
        'studio_versions',
        'internal_version_no',
        new_column_name='version_no',
        existing_type=sa.Integer(),
        existing_nullable=False,
    )
