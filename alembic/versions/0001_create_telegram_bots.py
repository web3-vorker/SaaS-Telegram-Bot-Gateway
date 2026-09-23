"""create telegram_bots table

Revision ID: 0001_create_telegram_bots
Revises:
Create Date: 2026-09-12
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_create_telegram_bots"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "telegram_bots",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("bot_tg_id", sa.BigInteger(), nullable=False),
        sa.Column("bot_username", sa.String(length=255), nullable=True),
        sa.Column("bot_token", sa.Text(), nullable=False),
        sa.Column("api_key", sa.Text(), nullable=False),
        sa.Column("owner_tg_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("bot_tg_id"),
        sa.UniqueConstraint("bot_token"),
    )
    op.create_index("ix_telegram_bots_owner_tg_id", "telegram_bots", ["owner_tg_id"])
    op.create_index("ix_telegram_bots_status", "telegram_bots", ["status"])


def downgrade() -> None:
    op.drop_index("ix_telegram_bots_status", table_name="telegram_bots")
    op.drop_index("ix_telegram_bots_owner_tg_id", table_name="telegram_bots")
    op.drop_table("telegram_bots")
