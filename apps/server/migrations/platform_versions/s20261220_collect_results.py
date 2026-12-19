"""Only a caller that collected a result may grant its files to another task."""

import sqlalchemy as sa
from alembic import op

revision = "s20261220_collect"
down_revision = "r20261220_tasks"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "delegation",
        sa.Column("collected_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade():
    op.drop_column("delegation", "collected_at")
