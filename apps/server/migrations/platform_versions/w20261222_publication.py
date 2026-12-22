"""Promote a tested version in place. Keep prior sessions and releases auditable."""

import sqlalchemy as sa
from alembic import op

revision = "w20261222_publication"
down_revision = "v20261222_effects"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "agent_definition",
        sa.Column("revision", sa.BigInteger(), nullable=False, server_default="1"),
    )
    op.add_column("agent_definition", sa.Column("candidate_version", sa.String(64)))
    op.add_column("agent_version", sa.Column("accepted_trial_task_id", sa.String(64)))
    op.add_column(
        "agent_version", sa.Column("published_at", sa.DateTime(timezone=True))
    )
    op.create_index("ix_task_version_id", "task", ["version_id"])
    op.add_column("conversation", sa.Column("agent_version", sa.String(64)))
    op.add_column("conversation", sa.Column("trial_revision", sa.BigInteger()))
    op.add_column(
        "conversation",
        sa.Column(
            "memory_enabled", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
    )
    # No old trial can certify a new release. Mark pre-cutover trial windows
    # stale and require fresh consent for live chats without a known version.
    op.execute("""
        UPDATE conversation SET trial_revision = 0, agent_id = substr(agent_id, 7)
        WHERE agent_id LIKE 'draft:%'
    """)
    op.execute("""
        UPDATE task_input SET execution_spec = execution_spec ||
            jsonb_build_object('trial', true, 'agent_id', substr(execution_spec->>'agent_id', 7))
        WHERE execution_spec->>'agent_id' LIKE 'draft:%'
    """)
    op.execute("""
        UPDATE conversation c SET agent_version = (
            SELECT t.version_id FROM task t WHERE t.conversation_id = c.id
            AND t.owner_id = c.user_id AND t.parent_id IS NULL
            ORDER BY t.created_at DESC, t.id DESC LIMIT 1
        ) WHERE c.agent_id IS NOT NULL AND c.trial_revision IS NULL
    """)
    # Older MCP releases have no proof of the service or catalog approved.
    op.execute("""
        UPDATE agent_definition SET published_version = NULL
        WHERE archived OR published_version IN (
            SELECT id FROM agent_version WHERE json_array_length(definition->'mcps') > 0
        )
    """)
    op.drop_column("agent_definition", "name")
    op.drop_column("agent_definition", "description")
    op.drop_column("conversation", "creator")


def downgrade():
    raise RuntimeError("Restore the backup taken before the publication migration")
