"""Only root requests have a client-supplied idempotency key."""

import sqlalchemy as sa
from alembic import op

revision = "t20261222_discovery"
down_revision = "s20261220_collect"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_index("uq_task_work", table_name="task")
    op.alter_column("task", "request_key", nullable=True)
    op.create_check_constraint(
        "task_root_request", "task", "parent_id IS NOT NULL OR request_key IS NOT NULL"
    )


def downgrade():
    op.drop_constraint("task_root_request", "task", type_="check")
    op.execute("UPDATE task SET request_key = id WHERE request_key IS NULL")
    op.alter_column("task", "request_key", nullable=False)
    op.create_index(
        "uq_task_work",
        "task",
        ["owner_id", "root_id", "request_key"],
        unique=True,
        postgresql_where=sa.text("parent_id IS NOT NULL"),
    )
