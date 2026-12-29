"""Owner and version scoped consent for direct workflow MCP calls."""

import sqlalchemy as sa
from alembic import op

revision = "af20261229_workflow_mcp"
down_revision = "ae20261229_studio"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workflow_mcp_access",
        sa.Column("owner_id", sa.Uuid(), primary_key=True),
        sa.Column("workflow_id", sa.String(64), primary_key=True),
        sa.Column("version_id", sa.String(64), primary_key=True),
        sa.Column("grant_id", sa.String(64), nullable=False),
        sa.Column("bindings", sa.JSON(), nullable=False),
        sa.Column("tools", sa.JSON(), nullable=False),
    )


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT 1 FROM workflow_mcp_access LIMIT 1")):
        raise RuntimeError("Cannot discard workflow tool grants")
    # Even non-MCP nodes can now carry fields rejected by the older graph parser.
    if op.get_bind().scalar(
        sa.text(
            """SELECT 1 FROM (
                SELECT graph FROM workflow_draft
                UNION ALL SELECT definition->'graph' FROM workflow_version
                UNION ALL SELECT execution_spec->'workflow'->'graph' FROM task_input
            ) AS stored
            CROSS JOIN LATERAL
                jsonb_array_elements(stored.graph->'nodes') AS nodes(node)
            WHERE node->>'operation' IN ('mcp', 'extract')
                OR node ? 'tool' OR node ? 'result_kind' OR node ? 'constants'
            LIMIT 1"""
        )
    ):
        raise RuntimeError("Cannot downgrade a workflow using the new graph format")
    op.drop_table("workflow_mcp_access")
