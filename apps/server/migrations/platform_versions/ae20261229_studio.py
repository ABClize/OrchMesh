"""Workflow editor and isolated foreground trials."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "ae20261229_studio"
down_revision = "ad20261229_workflows"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workflow_draft",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), nullable=False, index=True),
        sa.Column("graph", JSONB(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.String(64), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("archived", sa.Boolean(), nullable=False),
    )
    op.add_column(
        "conversation", sa.Column("workflow_draft_id", sa.String(64), index=True)
    )
    op.add_column("workflow_version", sa.Column("proof_id", sa.String(64)))
    op.drop_constraint("task_workflow_executor", "task", type_="check")
    op.create_check_constraint(
        "task_workflow_executor",
        "task",
        "workflow_version_id IS NULL OR "
        "(version_id IS NULL AND parent_id IS NULL AND NOT is_report)",
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM workflow_draft LIMIT 1")):
        raise RuntimeError("Cannot discard workflow drafts or trials")
    op.drop_constraint("task_workflow_executor", "task", type_="check")
    op.create_check_constraint(
        "task_workflow_executor",
        "task",
        "workflow_version_id IS NULL OR "
        "(version_id IS NULL AND background_for IS NOT NULL)",
    )
    op.drop_column("workflow_version", "proof_id")
    op.drop_column("conversation", "workflow_draft_id")
    op.drop_table("workflow_draft")
