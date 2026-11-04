"""Seed the original skill-creator bundle once, without changing user overrides."""

import hashlib
import json
import uuid
from importlib.resources import files

import sqlalchemy as sa
from alembic import op

revision = "h20261104_skill_creator"
down_revision = "g20261102_sessions"
branch_labels = None
depends_on = None


def upgrade():
    catalog = sa.table(
        "skill",
        sa.column("id", sa.String(64)),
        sa.column("name", sa.String(128)),
        sa.column("description", sa.Text()),
        sa.column("source", sa.Text()),
        sa.column("revision", sa.String(64)),
        sa.column("enabled", sa.Boolean()),
    )
    bundles = sa.table(
        "skill_revision",
        sa.column("id", sa.String(64)),
        sa.column("files", sa.JSON()),
        sa.column("definition", sa.JSON()),
    )
    connection = op.get_bind()
    if connection.scalar(
        sa.select(catalog.c.id).where(catalog.c.name == "skill-creator")
    ):
        return
    # Versioned migration asset: keep this bundle immutable for fresh installs.
    bundle = json.loads(
        files("orchmesh")
        .joinpath("resources/default-skills/skill-creator-ca45fc49.json")
        .read_text(encoding="utf-8")
    )
    digest = hashlib.sha256(
        json.dumps(bundle["files"], sort_keys=True).encode()
    ).hexdigest()
    if digest != bundle["revision"] or bundle["definition"]["name"] != "skill-creator":
        raise RuntimeError("Invalid bundled skill-creator snapshot")
    if not connection.scalar(sa.select(bundles.c.id).where(bundles.c.id == digest)):
        connection.execute(
            bundles.insert().values(
                id=digest, files=bundle["files"], definition=bundle["definition"]
            )
        )
    connection.execute(
        catalog.insert().values(
            id=str(uuid.uuid4()),
            name="skill-creator",
            description=bundle["definition"]["description"],
            source=bundle["source"],
            revision=digest,
            enabled=True,
        )
    )


def downgrade():
    # Catalog content may have been edited or bound since installation.
    # A schema downgrade must not delete that user data.
    pass
