"""compaction settings

Revision ID: c4e8a1d6f3b2
Revises: a1f3c9d2b7e4
Create Date: 2026-12-27 12:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c4e8a1d6f3b2"
down_revision: Union[str, Sequence[str], None] = "a1f3c9d2b7e4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "runtime_settings"
_CHECKS = {
    "runtime_settings_auto_compact_token_limit": "auto_compact_token_limit >= 0",
    "runtime_settings_post_turn_compact_percent": "post_turn_compact_percent BETWEEN 0 AND 100",
    "runtime_settings_async_compact_percent": "async_compact_percent BETWEEN 1 AND 100",
}


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("auto_compact_token_limit", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        _TABLE,
        sa.Column("post_turn_compact_percent", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        _TABLE,
        sa.Column("async_compact_enabled", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        _TABLE,
        sa.Column("async_compact_percent", sa.Integer(), server_default="65", nullable=False),
    )
    for name, condition in _CHECKS.items():
        op.create_check_constraint(name, _TABLE, condition)


def downgrade() -> None:
    for name in _CHECKS:
        op.drop_constraint(name, _TABLE, type_="check")
    op.drop_column(_TABLE, "async_compact_percent")
    op.drop_column(_TABLE, "async_compact_enabled")
    op.drop_column(_TABLE, "post_turn_compact_percent")
    op.drop_column(_TABLE, "auto_compact_token_limit")
