"""Remove the retired host workspace execution mode."""

from alembic import op

revision = "q20261106_container"
down_revision = "p20261106_workspace"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_column("task", "workspace_mode")


def downgrade():
    raise RuntimeError("Host workspace execution is no longer supported")
