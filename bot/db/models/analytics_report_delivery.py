from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column

from bot.db.base import Base


class AnalyticsReportDelivery(Base):
    __tablename__ = "analytics_report_deliveries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    action_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    correlation_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    report_id: Mapped[str | None] = mapped_column(String(36), nullable=True, unique=True)
    bot_tg_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    recipient_chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    api_key_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    business_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", index=True)
    report_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    failure_notified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sending_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
