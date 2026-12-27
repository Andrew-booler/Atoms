"""Phase 19 第一批：行为验收报告与版本验收状态。

- 新增 acceptance_reports：保存一次验收的结论、断言与最小证据；
- studio_versions 增加 acceptance_status：供版本列表读取与门禁判断。

只改结构与空列，不改写任何既有项目/版本数据。
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "r8m9n0a1b2c3"
down_revision: Union[str, None] = "q7l8m9n0a1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "studio_versions",
        sa.Column("acceptance_status", sa.String(length=16), nullable=True),
    )
    op.create_table(
        "acceptance_reports",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(length=255), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("iteration_id", sa.Integer(), nullable=True),
        sa.Column("version_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("assertions_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("results_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("runner", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_acceptance_reports_user_id", "acceptance_reports", ["user_id"])
    op.create_index("ix_acceptance_reports_project_id", "acceptance_reports", ["project_id"])
    op.create_index("ix_acceptance_reports_iteration_id", "acceptance_reports", ["iteration_id"])
    op.create_index("ix_acceptance_reports_version_id", "acceptance_reports", ["version_id"])


def downgrade() -> None:
    op.drop_index("ix_acceptance_reports_version_id", table_name="acceptance_reports")
    op.drop_index("ix_acceptance_reports_iteration_id", table_name="acceptance_reports")
    op.drop_index("ix_acceptance_reports_project_id", table_name="acceptance_reports")
    op.drop_index("ix_acceptance_reports_user_id", table_name="acceptance_reports")
    op.drop_table("acceptance_reports")
    op.drop_column("studio_versions", "acceptance_status")
