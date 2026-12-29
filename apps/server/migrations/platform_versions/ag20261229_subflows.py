"""Permit server-bound workflows inside the existing task tree."""

import sqlalchemy as sa
from alembic import op

revision = "ag20261229_subflows"
down_revision = "af20261229_workflow_mcp"
branch_labels = None
depends_on = None


def _executor(check: str):
    op.drop_constraint("task_workflow_executor", "task", type_="check")
    op.create_check_constraint(
        "task_workflow_executor", "task", "workflow_version_id IS NULL OR " + check
    )


def upgrade():
    _executor("(version_id IS NULL AND NOT is_report)")


def downgrade():
    if op.get_bind().scalar(
        sa.text(
            """SELECT 1 FROM task
            WHERE workflow_version_id IS NOT NULL AND parent_id IS NOT NULL
            UNION ALL SELECT 1 FROM (
                SELECT graph FROM workflow_draft
                UNION ALL SELECT definition->'graph' FROM workflow_version
                UNION ALL SELECT execution_spec->'workflow'->'graph' FROM task_input
            ) AS stored
            CROSS JOIN LATERAL
                jsonb_array_elements(stored.graph->'nodes') AS nodes(node)
            WHERE node->>'operation' = 'subflow' OR node ? 'subflow'
            LIMIT 1"""
        )
    ):
        raise RuntimeError("Cannot downgrade a workflow using subflows")
    _executor("(version_id IS NULL AND parent_id IS NULL AND NOT is_report)")
