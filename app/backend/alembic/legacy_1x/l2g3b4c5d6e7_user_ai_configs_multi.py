"""allow multiple user ai configs and add display name

Revision ID: l2g3b4c5d6e7
Revises: k1f2a3b4c5d6
Create Date: 2026-12-04

Phase 13 调整：每个用户最多 4 个 API Key。
- 去掉 user_id 唯一约束/索引，改为普通索引；
- 新增 name 列（用户自定义选项名，留空由服务端生成「模型N」）。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "l2g3b4c5d6e7"
down_revision: Union[str, None] = "k1f2a3b4c5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "user_ai_configs",
        sa.Column("name", sa.String(length=80), nullable=False, server_default="模型1"),
    )
    # 旧约束由 UniqueConstraint('user_id') 自动命名，旧索引单独创建，两者都要移除。
    op.drop_index("ix_user_ai_configs_user_id", table_name="user_ai_configs")
    op.drop_constraint("user_ai_configs_user_id_key", "user_ai_configs", type_="unique")
    op.create_index("ix_user_ai_configs_user_id", "user_ai_configs", ["user_id"], unique=False)


def downgrade() -> None:
    # 回滚前若存在同一用户的多个配置，创建唯一约束会失败，需由运维先行清理。
    op.drop_index("ix_user_ai_configs_user_id", table_name="user_ai_configs")
    op.create_index("ix_user_ai_configs_user_id", "user_ai_configs", ["user_id"], unique=True)
    op.create_unique_constraint("user_ai_configs_user_id_key", "user_ai_configs", ["user_id"])
    op.drop_column("user_ai_configs", "name")
