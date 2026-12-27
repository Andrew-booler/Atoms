"""add task queue items

Revision ID: k1f2a3b4c5d6
Revises: j0e1f2a3b4c5
Create Date: 2026-11-05

Phase 12：进程内任务队列的持久化表。状态机（queued/running/succeeded/failed/
cancelled）与暂停标记都在应用层守卫；数据库只负责持久化与按 position 排序。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "k1f2a3b4c5d6"
down_revision: Union[str, None] = "j0e1f2a3b4c5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "task_queue_items",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="queued"),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("payload", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("result", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error_reason", sa.String(length=64), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("enqueued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_task_queue_items_id"), "task_queue_items", ["id"], unique=False)
    op.create_index(op.f("ix_task_queue_items_user_id"), "task_queue_items", ["user_id"], unique=False)
    op.create_index(op.f("ix_task_queue_items_project_id"), "task_queue_items", ["project_id"], unique=False)
    op.create_index(
        "ix_task_queue_items_project_status",
        "task_queue_items",
        ["project_id", "status", "position"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_task_queue_items_project_status", table_name="task_queue_items")
    op.drop_index(op.f("ix_task_queue_items_project_id"), table_name="task_queue_items")
    op.drop_index(op.f("ix_task_queue_items_user_id"), table_name="task_queue_items")
    op.drop_index(op.f("ix_task_queue_items_id"), table_name="task_queue_items")
    op.drop_table("task_queue_items")
