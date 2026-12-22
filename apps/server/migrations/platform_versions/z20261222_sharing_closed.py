"""A private answer permanently closes delivery to other branches."""

import sqlalchemy as sa
from alembic import op

revision = "z20261222_sharing_closed"
down_revision = "y20261222_mcp_access"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task", sa.Column("sharing_closed_at", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("task", "sharing_closed_at")
