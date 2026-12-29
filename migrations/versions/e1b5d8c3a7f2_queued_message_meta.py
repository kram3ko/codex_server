"""queued message meta

Revision ID: e1b5d8c3a7f2
Revises: c9e3a7d5b2f4
Create Date: 2026-12-29 21:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e1b5d8c3a7f2"
down_revision: str | Sequence[str] | None = "c9e3a7d5b2f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "queued_messages",
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("queued_messages", "meta")
