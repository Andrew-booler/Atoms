"""split change_kind and generation_mode

Revision ID: n4i5d6e7f8g9
Revises: m3h4c5d6e7f8
Create Date: 2026-12-12

Phase 18 范围 5：统一命名。
- 旧 ``generation_mode`` 实际保存变更类型，重命名为 ``change_kind``；
- 新增 ``generation_mode`` 保存生成方式，默认 ``full``。
"""
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "n4i5d6e7f8g9"
down_revision: Union[str, None] = "m3h4c5d6e7f8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("studio_versions") as batch:
        batch.alter_column(
            "generation_mode",
            new_column_name="change_kind",
            existing_type=sa.String(length=16),
            existing_nullable=True,
        )
        batch.add_column(
            sa.Column(
                "generation_mode",
                sa.String(length=16),
                nullable=False,
                server_default="full",
            )
        )

    with op.batch_alter_table("studio_iterations") as batch:
        batch.alter_column(
            "generation_mode",
            new_column_name="change_kind",
            existing_type=sa.String(length=16),
            existing_nullable=False,
        )
        batch.add_column(
            sa.Column(
                "generation_mode",
                sa.String(length=16),
                nullable=False,
                server_default="full",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("studio_iterations") as batch:
        batch.drop_column("generation_mode")
        batch.alter_column(
            "change_kind",
            new_column_name="generation_mode",
            existing_type=sa.String(length=16),
            existing_nullable=False,
        )

    with op.batch_alter_table("studio_versions") as batch:
        batch.drop_column("generation_mode")
        batch.alter_column(
            "change_kind",
            new_column_name="generation_mode",
            existing_type=sa.String(length=16),
            existing_nullable=True,
        )
