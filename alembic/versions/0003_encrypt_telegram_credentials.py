"""rename Telegram credential columns for encrypted storage

Revision ID: 0003_encrypt_telegram_credentials
Revises: 0002_remove_redundant_bot_tg_id_index
Create Date: 2026-09-13
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_encrypt_telegram_credentials"
down_revision: Union[str, Sequence[str], None] = "0002_remove_redundant_bot_tg_id_index"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("telegram_bots", "bot_token", new_column_name="bot_token_encrypted")
    op.alter_column("telegram_bots", "api_key", new_column_name="api_key_encrypted")


def downgrade() -> None:
    op.alter_column("telegram_bots", "bot_token_encrypted", new_column_name="bot_token")
    op.alter_column("telegram_bots", "api_key_encrypted", new_column_name="api_key")