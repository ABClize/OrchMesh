"""One approval per deferred call. Acknowledging uncertainty is not a receipt."""

import sqlalchemy as sa
from alembic import op

revision = "u20261222_human"
down_revision = "t20261222_discovery"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("action_kind", "pending_action", type_="check")
    op.create_check_constraint(
        "action_kind",
        "pending_action",
        "kind IN ('question','wait','review','join','approval')",
    )
    op.add_column(
        "task_operation", sa.Column("acknowledged_at", sa.DateTime(timezone=True))
    )
    op.drop_index("uq_task_inflight", table_name="task_operation")
    op.execute("""
        UPDATE task_operation AS o
        SET acknowledged_at = COALESCE((
            SELECT max(p.resolved_at) FROM pending_action p
            WHERE p.task_id = o.task_id AND p.kind = 'review'
              AND p.payload->>'operation_id' = o.operation_id
        ), o.registered_at), receipt = NULL
        WHERE o.receipt->>'acknowledged' = 'true'
    """)
    op.create_index(
        "uq_task_inflight",
        "task_operation",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("receipt IS NULL AND acknowledged_at IS NULL"),
    )


def downgrade():
    # Approved decisions and late receipts cannot safely be represented by V2.14.
    raise RuntimeError("Restore the backup taken before the human action migration")
