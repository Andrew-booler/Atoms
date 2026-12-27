"""Phase 20 第一批：验收失败后的定向修复尝试审计。

新增 acceptance_repairs：记录每一次定向修复的定位结论、补丁目标、轮次、
结果报告与短原因。只新增表与索引，不改写既有项目、版本与验收报告数据。
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "t1o2p3q4r5s6"
down_revision: Union[str, None] = "s9n0o1p2q3r4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "acceptance_repairs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("iteration_id", sa.Integer(), nullable=True),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("base_report_id", sa.Integer(), nullable=True),
        sa.Column("round", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("target", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("plan_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("result_report_id", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_acceptance_repairs_user_id", "acceptance_repairs", ["user_id"])
    op.create_index("ix_acceptance_repairs_project_id", "acceptance_repairs", ["project_id"])
    op.create_index("ix_acceptance_repairs_iteration_id", "acceptance_repairs", ["iteration_id"])
    op.create_index("ix_acceptance_repairs_version_id", "acceptance_repairs", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_acceptance_repairs_version_id", table_name="acceptance_repairs")
    op.drop_index("ix_acceptance_repairs_iteration_id", table_name="acceptance_repairs")
    op.drop_index("ix_acceptance_repairs_project_id", table_name="acceptance_repairs")
    op.drop_index("ix_acceptance_repairs_user_id", table_name="acceptance_repairs")
    op.drop_table("acceptance_repairs")
