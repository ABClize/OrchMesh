"""Allow completed task trees to be removed from administrator lists."""

import sqlalchemy as sa
from alembic import op

revision = "f20261102_task_delete"
down_revision = "e20261028_skills"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task", sa.Column("admin_deleted_at", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("task", "admin_deleted_at")
