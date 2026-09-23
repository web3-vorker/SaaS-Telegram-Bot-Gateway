"""add per-bot timezone offset

Revision ID: 0005_add_timezone_offset
Revises: 0004_encrypt_and_fingerprint_credentials
Create Date: 2026-09-15
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_add_timezone_offset"
down_revision: Union[str, Sequence[str], None] = "0004_encrypt_and_fingerprint_credentials"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "telegram_bots",
        sa.Column("timezone_offset_hours", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("telegram_bots", "timezone_offset_hours")
