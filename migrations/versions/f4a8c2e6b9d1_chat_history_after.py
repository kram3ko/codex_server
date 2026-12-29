"""chat history after

Revision ID: f4a8c2e6b9d1
Revises: e1b5d8c3a7f2
Create Date: 2026-12-29 23:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4a8c2e6b9d1"
down_revision: str | Sequence[str] | None = "e1b5d8c3a7f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chats", sa.Column("history_after_message_id", sa.BigInteger(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("chats", "history_after_message_id")
