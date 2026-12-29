"""Record worker supplements, stop provenance and per-report read state."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "ac20261229_followups"
down_revision = "ab20261229_report_kind"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task", sa.Column("supplements", JSONB()))
    op.add_column(
        "task",
        sa.Column(
            "stopped_by_owner", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
    )
    op.add_column("task", sa.Column("report_read_at", sa.DateTime(timezone=True)))


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT 1 FROM task WHERE supplements IS NOT NULL "
            "OR stopped_by_owner OR report_read_at IS NOT NULL LIMIT 1"
        )
    ):
        raise RuntimeError("Cannot discard follow-up history")
    for name in ("report_read_at", "stopped_by_owner", "supplements"):
        op.drop_column("task", name)
