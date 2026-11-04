"""Retain deleted authoring records and their immutable audit references."""

import sqlalchemy as sa
from alembic import op

revision = "l20261104_skill_draft_delete"
down_revision = "k20261104_skill_installs"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("skill_draft", sa.Column("deleted_at", sa.String(), nullable=True))


def downgrade():
    raise RuntimeError("Export deleted skill authoring records before rollback")
