"""Private MCP addresses and encrypted connection credentials."""

import sqlalchemy as sa
from alembic import op

revision = "j20261104_mcp"
down_revision = "i20261104_skill_review"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "mcp_server",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("encrypted_config", sa.Text(), nullable=False),
        sa.Column("last_probe", sa.JSON()),
        sa.UniqueConstraint("owner_id", "name"),
    )
    op.create_index("ix_mcp_server_owner_id", "mcp_server", ["owner_id"])


def downgrade():
    raise RuntimeError("Export MCP settings before removing this schema")
