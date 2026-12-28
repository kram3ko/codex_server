"""chat projects changed

Revision ID: c9e3a7d5b2f4
Revises: b7d1f3a9c5e2
Create Date: 2026-12-28 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9e3a7d5b2f4"
down_revision: str | Sequence[str] | None = "b7d1f3a9c5e2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chats",
        sa.Column("projects_changed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Chats whose projects were changed on a live thread before this column
    # existed may not have told Codex; their next turn does.
    op.execute(
        "UPDATE chats SET projects_changed = true "
        "WHERE codex_thread_id IS NOT NULL "
        "AND (project IS NOT NULL OR related_projects <> '{}')"
    )


def downgrade() -> None:
    op.drop_column("chats", "projects_changed")
