"""Seed agent-creator and install it once for existing accounts."""

import hashlib
import json
import uuid
from datetime import UTC, datetime
from importlib.resources import files

import sqlalchemy as sa
from alembic import op

revision = "m20261104_agent_creator"
down_revision = "l20261104_skill_draft_delete"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    metadata = sa.MetaData()
    skills = sa.Table("skill", metadata, autoload_with=connection)
    bundles = sa.Table("skill_revision", metadata, autoload_with=connection)
    publications = sa.Table("skill_publication", metadata, autoload_with=connection)
    installs = sa.Table("skill_installation", metadata, autoload_with=connection)
    existing = (
        connection.execute(sa.select(skills).where(skills.c.name == "agent-creator"))
        .mappings()
        .first()
    )
    if existing:
        identifier, enabled = existing["id"], existing["enabled"]
    else:
        bundle = json.loads(
            files("orchmesh")
            .joinpath("resources/default-skills/agent-creator-v1.json")
            .read_text(encoding="utf-8")
        )
        digest = hashlib.sha256(
            json.dumps(bundle["files"], sort_keys=True).encode()
        ).hexdigest()
        if (
            digest != bundle["revision"]
            or bundle["definition"]["name"] != "agent-creator"
        ):
            raise RuntimeError("Invalid bundled agent-creator snapshot")
        if not connection.scalar(sa.select(bundles.c.id).where(bundles.c.id == digest)):
            connection.execute(
                bundles.insert().values(
                    id=digest, files=bundle["files"], definition=bundle["definition"]
                )
            )
        identifier, enabled = str(uuid.uuid4()), True
        connection.execute(
            skills.insert().values(
                id=identifier,
                name="agent-creator",
                description=bundle["definition"]["description"],
                source=bundle["source"],
                revision=digest,
                enabled=enabled,
            )
        )
        connection.execute(
            publications.insert().values(skill_id=identifier, revision=digest)
        )
    # No startup reseeding: deleting, disabling or removing the Skill is durable.
    if enabled and "user" in sa.inspect(connection).get_table_names():
        users = sa.Table("user", metadata, autoload_with=connection)
        for owner in connection.scalars(sa.select(users.c.id)):
            installed = connection.scalar(
                sa.select(installs.c.skill_id).where(
                    installs.c.owner_id == owner, installs.c.skill_id == identifier
                )
            )
            if not installed:
                connection.execute(
                    installs.insert().values(
                        owner_id=owner,
                        skill_id=identifier,
                        name="agent-creator",
                        created_at=datetime.now(UTC).isoformat(),
                    )
                )


def downgrade():
    # This is user-editable catalog data; preserve revisions and bindings.
    pass
