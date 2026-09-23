"""remove redundant bot_tg_id index

Revision ID: 0002_remove_redundant_bot_tg_id_index
Revises: 0001_create_telegram_bots
Create Date: 2026-09-12
"""
from typing import Sequence, Union

from alembic import op


revision: str = "0002_remove_redundant_bot_tg_id_index"
down_revision: Union[str, Sequence[str], None] = "0001_create_telegram_bots"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_telegram_bots_bot_tg_id", table_name="telegram_bots")


def downgrade() -> None:
    op.create_index(
        "ix_telegram_bots_bot_tg_id",
        "telegram_bots",
        ["bot_tg_id"],
    )
