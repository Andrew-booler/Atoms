"""add project context and knowledge tables

Revision ID: j0e1f2a3b4c5
Revises: i9d0e1f2a3b4
Create Date: 2026-11-04
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "j0e1f2a3b4c5"
down_revision: Union[str, None] = "i9d0e1f2a3b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "project_contexts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("system_prompt", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "project_id", name="uq_project_contexts_user_project"),
    )
    op.create_index(op.f("ix_project_contexts_user_id"), "project_contexts", ["user_id"], unique=False)
    op.create_index(op.f("ix_project_contexts_project_id"), "project_contexts", ["project_id"], unique=False)

    op.create_table(
        "project_knowledge",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("project_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_project_knowledge_id"), "project_knowledge", ["id"], unique=False)
    op.create_index(op.f("ix_project_knowledge_user_id"), "project_knowledge", ["user_id"], unique=False)
    op.create_index(op.f("ix_project_knowledge_project_id"), "project_knowledge", ["project_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_project_knowledge_project_id"), table_name="project_knowledge")
    op.drop_index(op.f("ix_project_knowledge_user_id"), table_name="project_knowledge")
    op.drop_index(op.f("ix_project_knowledge_id"), table_name="project_knowledge")
    op.drop_table("project_knowledge")
    op.drop_index(op.f("ix_project_contexts_project_id"), table_name="project_contexts")
    op.drop_index(op.f("ix_project_contexts_user_id"), table_name="project_contexts")
    op.drop_table("project_contexts")
