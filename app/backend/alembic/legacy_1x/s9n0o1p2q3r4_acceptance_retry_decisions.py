"""Phase 19 第二批：验收重试审计与失败终态决策。

- acceptance_reports 增加 attempt / retry_of_report_id / deleted_assertions_json：
  记录“带失败证据重试一次”的轮次与用户确认删除的回归断言；
- 新增 acceptance_decisions：记录失败后的保留/手动修复/带风险发布决策。

只做增量结构与默认值，不改写既有报告与版本数据。
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "s9n0o1p2q3r4"
down_revision: Union[str, None] = "r8m9n0a1b2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "acceptance_reports",
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "acceptance_reports",
        sa.Column("retry_of_report_id", sa.Integer(), nullable=True),
    )
    op.add_column(
        "acceptance_reports",
        sa.Column(
            "deleted_assertions_json", sa.Text(), nullable=False, server_default="[]"
        ),
    )
    op.create_table(
        "acceptance_decisions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("version_id", sa.Integer(), nullable=False),
        sa.Column("report_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_acceptance_decisions_user_id", "acceptance_decisions", ["user_id"])
    op.create_index("ix_acceptance_decisions_project_id", "acceptance_decisions", ["project_id"])
    op.create_index("ix_acceptance_decisions_version_id", "acceptance_decisions", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_acceptance_decisions_version_id", table_name="acceptance_decisions")
    op.drop_index("ix_acceptance_decisions_project_id", table_name="acceptance_decisions")
    op.drop_index("ix_acceptance_decisions_user_id", table_name="acceptance_decisions")
    op.drop_table("acceptance_decisions")
    op.drop_column("acceptance_reports", "deleted_assertions_json")
    op.drop_column("acceptance_reports", "retry_of_report_id")
    op.drop_column("acceptance_reports", "attempt")
