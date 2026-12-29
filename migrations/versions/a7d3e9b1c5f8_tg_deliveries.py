"""tg deliveries

Revision ID: a7d3e9b1c5f8
Revises: f4a8c2e6b9d1
Create Date: 2026-12-29 23:30:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3e9b1c5f8"
down_revision: str | Sequence[str] | None = "f4a8c2e6b9d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tg_deliveries",
        sa.Column("turn_id", sa.BigInteger(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("parts_sent", sa.Integer(), server_default="0", nullable=False),
        sa.Column("shown_chars", sa.Integer(), nullable=True),
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["turn_id"], ["turns.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("turn_id"),
    )
    # Telegram turns already finished were shown by the bot before deliveries
    # were kept; they are recorded as delivered so none is sent again.
    op.execute(
        "INSERT INTO tg_deliveries (turn_id, delivered_at) "
        "SELECT turns.id, now() FROM turns JOIN chats ON chats.id = turns.chat_id "
        "WHERE chats.source = 'TELEGRAM' "
        "AND turns.status::text IN ('COMPLETED', 'FAILED', 'CANCELLED')"
    )


def downgrade() -> None:
    op.drop_table("tg_deliveries")
