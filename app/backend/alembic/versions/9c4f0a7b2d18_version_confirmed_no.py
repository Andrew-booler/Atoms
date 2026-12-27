"""版本确认序号：version_no 保留草稿行号，confirmed_no 承担确认序（vN）

Revision ID: 9c4f0a7b2d18
Revises: beb393d4c735
Create Date: 2026-12-27 23:40:00.000000

回填口径：2.0 N0 期只有“显式存为版本”的行才有 tag，确认顺序即这些行的存版本
先后；数据库读不到 Git reflog，因此按项目内 version_no（动作序）升序回填。
既有 tag 一律不改名、不移动：回填后 tag 名与 confirmed_no 不一致的行保留原
tag，由对账（tag_drift / 启动自检）报告，不做强写。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '9c4f0a7b2d18'
down_revision: Union[str, Sequence[str], None] = 'beb393d4c735'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('studio_versions', sa.Column('confirmed_no', sa.Integer(), nullable=True))
    op.create_index(
        op.f('ix_studio_versions_confirmed_no'),
        'studio_versions',
        ['confirmed_no'],
        unique=False,
    )
    # 已有版本行一次性重排：已存为版本（tag 非空）的行按项目分组编号 1..N。
    op.execute(
        """
        UPDATE studio_versions AS v
        SET confirmed_no = ranked.rn
        FROM (
            SELECT id,
                   ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY version_no, id) AS rn
            FROM studio_versions
            WHERE tag IS NOT NULL
        ) AS ranked
        WHERE v.id = ranked.id
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_studio_versions_confirmed_no'), table_name='studio_versions')
    op.drop_column('studio_versions', 'confirmed_no')
