"""验收报告绑定产物内容指纹 content_sha256

Revision ID: a72d5e4c1b08
Revises: 4e1b7c9a2f30
Create Date: 2026-12-28 10:20:00.000000

口径（N1）：报告记录执行时产物入口文件的 sha256；父版本回归断言只在报告
摘要与父版本当前内容一致时才可复用，报告与内容对不上时判不匹配，不判通过。
历史报告没有摘要，保持 NULL，读取方按“不匹配”处理，不回溯补算。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a72d5e4c1b08'
down_revision: Union[str, Sequence[str], None] = '4e1b7c9a2f30'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'acceptance_reports',
        sa.Column('content_sha256', sa.String(length=80), nullable=True),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('acceptance_reports', 'content_sha256')
