"""add analytics report delivery state

Revision ID: 0006_add_analytics_report_deliveries
Revises: 0005_add_timezone_offset
Create Date: 2026-12-12
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006_add_analytics_report_deliveries"
down_revision: Union[str, Sequence[str], None] = "0005_add_timezone_offset"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "analytics_report_deliveries",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("action_key", sa.String(length=255), nullable=False),
        sa.Column("idempotency_key", sa.String(length=36), nullable=False),
        sa.Column("correlation_id", sa.String(length=36), nullable=False),
        sa.Column("report_id", sa.String(length=36), nullable=True),
        sa.Column("bot_tg_id", sa.BigInteger(), nullable=False),
        sa.Column("recipient_chat_id", sa.BigInteger(), nullable=False),
        sa.Column("api_key_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("business_id", sa.String(length=128), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="PENDING"),
        sa.Column("report_status", sa.String(length=16), nullable=True),
        sa.Column("error_code", sa.String(length=128), nullable=True),
        sa.Column("failure_notified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sending_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("action_key"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("correlation_id"),
        sa.UniqueConstraint("report_id"),
    )
    op.create_index(
        "ix_analytics_report_deliveries_bot_tg_id",
        "analytics_report_deliveries",
        ["bot_tg_id"],
    )
    op.create_index(
        "ix_analytics_report_deliveries_status",
        "analytics_report_deliveries",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index("ix_analytics_report_deliveries_status", table_name="analytics_report_deliveries")
    op.drop_index("ix_analytics_report_deliveries_bot_tg_id", table_name="analytics_report_deliveries")
    op.drop_table("analytics_report_deliveries")
