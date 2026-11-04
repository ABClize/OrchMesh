"""Private skill drafts, frozen submissions, reviews and public provenance."""

import sqlalchemy as sa
from alembic import op

revision = "i20261104_skill_review"
down_revision = "h20261104_skill_creator"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("skill", sa.Column("author_id", sa.Uuid(), nullable=True))
    op.create_index("ix_skill_author_id", "skill", ["author_id"])
    op.add_column("conversation", sa.Column("skill_trial", sa.JSON(), nullable=True))
    op.create_table(
        "skill_publication",
        sa.Column("skill_id", sa.String(64), primary_key=True),
        sa.Column("revision", sa.String(64), primary_key=True),
    )
    op.create_table(
        "skill_draft",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("public_skill_id", sa.String(64)),
        sa.Column("pending_id", sa.String(64)),
        sa.Column("source_task_id", sa.String(64)),
        sa.Column("created_at", sa.String(), nullable=False),
    )
    op.create_index("ix_skill_draft_owner_id", "skill_draft", ["owner_id"])
    op.create_table(
        "skill_submission",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("draft_id", sa.String(64), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("public_skill_id", sa.String(64)),
        sa.Column("base_revision", sa.String(64)),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("reviewer_id", sa.Uuid()),
        sa.Column("reviewed_at", sa.String()),
        sa.Column("published_skill_id", sa.String(64)),
        sa.Column("created_at", sa.String(), nullable=False),
        sa.UniqueConstraint("draft_id", "request_id"),
    )
    for column in ("draft_id", "owner_id", "status"):
        op.create_index(f"ix_skill_submission_{column}", "skill_submission", [column])
    # Before private authoring existed, every stored bundle was public. Retain
    # historical versions by name, including versions no longer used by Tasks.
    catalog = sa.table("skill", sa.column("id"), sa.column("name"))
    bundles = sa.table(
        "skill_revision", sa.column("id"), sa.column("definition", sa.JSON())
    )
    connection = op.get_bind()
    by_name = dict(connection.execute(sa.select(catalog.c.name, catalog.c.id)).all())
    for identifier, definition in connection.execute(sa.select(bundles)):
        if definition["name"] in by_name:
            connection.execute(
                sa.table(
                    "skill_publication", sa.column("skill_id"), sa.column("revision")
                )
                .insert()
                .values(
                    skill_id=by_name[definition["name"]],
                    revision=identifier,
                )
            )


def downgrade():
    raise RuntimeError(
        "Private authoring and review data must be preserved; export before rollback"
    )
