"""Separate exact input identity from similarity checks on unconfirmed effects."""

import sqlalchemy as sa
from alembic import op

revision = "v20261222_effects"
down_revision = "u20261222_human"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("task_operation", "input_ref", new_column_name="effect_ref")
    op.add_column("task_operation", sa.Column("request_ref", sa.String(64)))
    op.add_column("task_operation", sa.Column("lookup_tool", sa.String()))
    # The old digest discarded the file guard or command timeout. It remains
    # useful for duplicate warnings but must never authorize an exact replay.
    op.execute("""
        UPDATE task_operation SET request_ref = effect_ref
        WHERE tool NOT IN ('write', 'edit', 'run_command')
    """)


def downgrade():
    raise RuntimeError("Restore the backup taken before the operation migration")
