"""Personal skill installations, without copying bundles or changing history."""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "k20261104_skill_installs"
down_revision = "j20261104_mcp"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "skill_installation",
        sa.Column("owner_id", sa.Uuid(), primary_key=True),
        sa.Column("skill_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("created_at", sa.String(), nullable=False),
    )
    connection = op.get_bind()
    # Preserve the existing built-in creator for current accounts. Other public
    # skills are added explicitly by their users. Never rerun this on startup.
    if "user" not in sa.inspect(connection).get_table_names():
        return
    metadata = sa.MetaData()
    users = sa.Table("user", metadata, autoload_with=connection)
    skills = sa.Table("skill", metadata, autoload_with=connection)
    installs = sa.Table("skill_installation", metadata, autoload_with=connection)
    creator = connection.execute(
        sa.select(skills.c.id, skills.c.name).where(
            skills.c.name == "skill-creator", skills.c.enabled.is_(True)
        )
    ).first()
    if creator:
        for owner in connection.scalars(sa.select(users.c.id)):
            connection.execute(
                installs.insert().values(
                    owner_id=owner,
                    skill_id=creator.id,
                    name=creator.name,
                    created_at=datetime.now(UTC).isoformat(),
                )
            )


def downgrade():
    raise RuntimeError(
        "Export personal skill installations before removing this schema"
    )
