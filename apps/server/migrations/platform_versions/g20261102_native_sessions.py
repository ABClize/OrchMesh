"""Bind conversations to native DSH Sessions without rewriting old logs."""

import sqlalchemy as sa
from alembic import op

revision = "g20261102_sessions"
down_revision = "f20261102_task_delete"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation", sa.Column("session_id", sa.String(64), nullable=True))
    op.create_unique_constraint(
        "uq_conversation_session_id", "conversation", ["session_id"]
    )
    op.add_column("conversation", sa.Column("session_fork", sa.JSON(), nullable=True))
    op.add_column("conversation", sa.Column("history_notice", sa.Text(), nullable=True))
    op.add_column("task", sa.Column("session_id", sa.String(64), nullable=True))
    op.create_index("ix_task_session_id", "task", ["session_id"])
    op.add_column("task", sa.Column("session_start_seq", sa.Integer(), nullable=True))
    op.add_column("task", sa.Column("session_end_seq", sa.Integer(), nullable=True))
    # Old per-Task logs cannot be merged by the official fork primitive. Keep
    # them readable and their execution mapping intact; continuation forks one
    # explicit native prefix instead of replaying UI projections as model input.
    op.execute(
        sa.text("""
        UPDATE conversation SET legacy = true,
          history_notice = '旧版对话由独立任务日志组成。'
            || '创建分支时继承最近任务的原生日志；更早的任务仍可在原对话查看。'
        WHERE legacy = false AND EXISTS (
          SELECT 1 FROM task WHERE task.conversation_id = conversation.id
        )
    """)
    )


def downgrade():
    raise RuntimeError("Native Session bindings cannot be removed losslessly")
