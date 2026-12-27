"""chat pins and archive

Revision ID: e7a3c9f1b6d4
Revises: d5f9b2e7a4c1
Create Date: 2026-12-27 15:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e7a3c9f1b6d4"
down_revision: Union[str, Sequence[str], None] = "d5f9b2e7a4c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chats", sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chats", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("chats", "archived_at")
    op.drop_column("chats", "pinned_at")
