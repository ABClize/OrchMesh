"""Reconnect a draft card to its private trial after a page reload."""

import sqlalchemy as sa
from alembic import op

revision = "x20261222_trial_card"
down_revision = "w20261222_publication"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("conversation", sa.Column("trial_card_id", sa.Uuid()))


def downgrade():
    op.drop_column("conversation", "trial_card_id")
