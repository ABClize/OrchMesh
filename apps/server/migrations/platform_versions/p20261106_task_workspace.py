"""Opt new Tasks into container-local scratch without rewriting historical files."""

import sqlalchemy as sa
from alembic import op

revision = "p20261106_workspace"
down_revision = "n20261104_builtin_skills"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "task",
        sa.Column(
            "workspace_mode", sa.String(16), nullable=False, server_default="bind"
        ),
    )
    op.add_column(
        "task", sa.Column("workspace_cleaned_at", sa.String(64), nullable=True)
    )


def downgrade():
    raise RuntimeError("Container workspace lifecycle cannot be removed losslessly")
