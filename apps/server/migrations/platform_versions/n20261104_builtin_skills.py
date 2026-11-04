"""Protect the application's mandatory creator Skills."""

import sqlalchemy as sa
from alembic import op

revision = "n20261104_builtin_skills"
down_revision = "m20261104_agent_creator"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "skill",
        sa.Column("builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    skills = sa.table(
        "skill", sa.column("name"), sa.column("builtin"), sa.column("enabled")
    )
    op.get_bind().execute(
        skills.update()
        .where(skills.c.name.in_(["skill-creator", "agent-creator"]))
        .values(builtin=True, enabled=True)
    )


def downgrade():
    raise RuntimeError("Mandatory built-in Skill protection must not be removed")
