"""Workflow executor and node progress belong to a background task."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "ad20261229_workflows"
down_revision = "ac20261229_followups"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("agent_mcp_access_pkey", "agent_mcp_access", type_="primary")
    op.create_primary_key(
        "agent_mcp_access_pkey",
        "agent_mcp_access",
        ["owner_id", "agent_id", "version_id"],
    )
    op.add_column(
        "agent_version",
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "workflow_version",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_id", sa.String(64), nullable=False),
        sa.Column("definition", JSONB(), nullable=False),
        sa.Column("current", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "uq_workflow_current",
        "workflow_version",
        ["owner_id", "workflow_id"],
        unique=True,
        postgresql_where=sa.text("current IS TRUE"),
    )
    op.add_column("task", sa.Column("workflow_version_id", sa.String(64)))
    op.add_column("task", sa.Column("workflow_steps", JSONB()))
    op.create_check_constraint(
        "task_workflow_executor",
        "task",
        "workflow_version_id IS NULL OR "
        "(version_id IS NULL AND background_for IS NOT NULL)",
    )


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            "SELECT 1 FROM task WHERE workflow_version_id IS NOT NULL "
            "UNION ALL SELECT 1 FROM workflow_version "
            "UNION ALL SELECT 1 FROM agent_version WHERE disabled LIMIT 1"
        )
    ):
        raise RuntimeError("Cannot discard workflow history")
    if op.get_bind().scalar(
        sa.text(
            "SELECT 1 FROM agent_mcp_access GROUP BY owner_id, agent_id "
            "HAVING COUNT(*)>1 LIMIT 1"
        )
    ):
        raise RuntimeError("Cannot collapse versioned consent")
    op.drop_constraint("agent_mcp_access_pkey", "agent_mcp_access", type_="primary")
    op.create_primary_key(
        "agent_mcp_access_pkey", "agent_mcp_access", ["owner_id", "agent_id"]
    )
    op.drop_column("agent_version", "disabled")
    op.drop_table("workflow_version")
    op.drop_constraint("task_workflow_executor", "task", type_="check")
    op.drop_column("task", "workflow_steps")
    op.drop_column("task", "workflow_version_id")
