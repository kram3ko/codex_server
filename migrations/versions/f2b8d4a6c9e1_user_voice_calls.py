"""user voice calls

Revision ID: f2b8d4a6c9e1
Revises: e7a3c9f1b6d4
Create Date: 2026-12-28 10:00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f2b8d4a6c9e1"
down_revision: Union[str, Sequence[str], None] = "e7a3c9f1b6d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("voice_calls", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("users", sa.Column("call_voice", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "call_voice")
    op.drop_column("users", "voice_calls")
