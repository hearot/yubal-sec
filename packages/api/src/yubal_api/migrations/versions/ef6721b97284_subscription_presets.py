"""Opt-in smart playlists on existing and new subscriptions."""

import sqlalchemy as sa
from alembic import op

revision = "ef6721b97284"
down_revision = "7c1e5a9d2f40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "subscriptions",
        sa.Column("smart_playlists", sa.JSON(), nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("subscriptions", "smart_playlists")
