"""Personal MCP authorization for one published agent version."""

import sqlalchemy as sa
from alembic import op

revision = "y20261222_mcp_access"
down_revision = "x20261222_trial_card"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "agent_mcp_access",
        sa.Column("owner_id", sa.Uuid(), primary_key=True),
        sa.Column("agent_id", sa.String(64), primary_key=True),
        sa.Column("version_id", sa.String(64), nullable=False),
        sa.Column("grant_id", sa.String(64), nullable=False),
        sa.Column("bindings", sa.JSON(), nullable=False),
    )


def downgrade():
    op.drop_table("agent_mcp_access")
