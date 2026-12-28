"""chat project

Revision ID: a4c8e2f6b1d3
Revises: f2b8d4a6c9e1
Create Date: 2026-12-28 20:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4c8e2f6b1d3"
down_revision: str | Sequence[str] | None = "f2b8d4a6c9e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chats", sa.Column("project", sa.String(length=255), nullable=True))


def downgrade() -> None:
    op.drop_column("chats", "project")
