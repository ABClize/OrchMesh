"""Separate an automatic foreground report from its reviewer's version."""

import sqlalchemy as sa
from alembic import op

revision = "ab20261229_report_kind"
down_revision = "aa20261229_background"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "task",
        sa.Column("is_report", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Earlier local previews used a synthetic version. Keep the original
    # history and frozen inputs intact. Only mark their purpose.
    op.execute("UPDATE task SET is_report = true WHERE version_id = 'report-v1'")
    op.create_check_constraint(
        "task_report_foreground",
        "task",
        "NOT is_report OR (parent_id IS NULL AND background_for IS NULL)",
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT 1 FROM task WHERE is_report "
            "AND version_id IS DISTINCT FROM 'report-v1' LIMIT 1"
        )
    ):
        raise RuntimeError("Cannot discard automatic report identities")
    op.drop_constraint("task_report_foreground", "task", type_="check")
    op.drop_column("task", "is_report")
