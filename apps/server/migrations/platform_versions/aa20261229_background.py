"""Allow independent assignments beside the one writer of the chat history."""

import sqlalchemy as sa
from alembic import op

revision = "aa20261229_background"
down_revision = "z20261222_sharing_closed"
branch_labels = None
depends_on = None


def _active_root(where: str):
    op.drop_index("uq_task_active_root", table_name="task")
    op.create_index(
        "uq_task_active_root",
        "task",
        ["owner_id", "conversation_id"],
        unique=True,
        postgresql_where=sa.text(f"parent_id IS NULL AND outcome IS NULL{where}"),
    )


def upgrade():
    op.add_column("task", sa.Column("background_for", sa.String(64)))
    op.add_column("task", sa.Column("reported_by", sa.String(64)))
    op.create_check_constraint(
        "task_background_origin",
        "task",
        "background_for IS NULL OR (parent_id IS NULL AND background_for <> id)",
    )
    op.create_check_constraint(
        "task_reported",
        "task",
        "reported_by IS NULL OR (background_for IS NOT NULL AND outcome IS NOT NULL)",
    )
    _active_root(" AND background_for IS NULL")


def downgrade():
    if op.get_bind().scalar(
        sa.text("SELECT 1 FROM task WHERE background_for IS NOT NULL LIMIT 1")
    ):
        raise RuntimeError(
            "Cannot discard background ownership or rewrite chat history"
        )
    _active_root("")
    op.drop_constraint("task_reported", "task", type_="check")
    op.drop_constraint("task_background_origin", "task", type_="check")
    op.drop_column("task", "reported_by")
    op.drop_column("task", "background_for")
