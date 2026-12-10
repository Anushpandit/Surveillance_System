"""Phase 5: SQLAlchemy ORM models for persisted security events."""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.database import Base


class NotificationModel(Base):
    """Delivery-ledger row tracking one outbound alert for a security event.

    Statuses: ``pending`` (generated, queued), ``sent`` (provider accepted),
    ``failed`` (all retries exhausted), ``skipped`` (disabled/unconfigured).
    ``acknowledged_at`` is stamped when the linked incident is acknowledged.
    """

    __tablename__ = "notification_ledger"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    channel: Mapped[str] = mapped_column(String(30), nullable=False, default="telegram")
    recipient: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "event_id": self.event_id,
            "channel": self.channel,
            "recipient": self.recipient,
            "status": self.status,
            "attempts": self.attempts,
            "last_error": self.last_error,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "acknowledged_at": self.acknowledged_at.isoformat()
            if self.acknowledged_at
            else None,
        }


class EventModel(Base):
    """Database representation of an in-memory ``SecurityEvent``."""

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_type_timestamp", "event_type", "timestamp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    label: Mapped[str | None] = mapped_column(String(100), nullable=True)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(255), nullable=False)
    screenshot_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_false_positive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    severity: Mapped[str] = mapped_column(
        String(20), default="medium", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(20), default="new", nullable=False, index=True
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation for API responses."""

        return {
            "id": self.id,
            "event_type": self.event_type,
            "label": self.label,
            "confidence": round(self.confidence, 3),
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "source": self.source,
            "screenshot_path": self.screenshot_path,
            "reviewed": self.reviewed,
            "is_false_positive": self.is_false_positive,
            "severity": self.severity,
            "status": self.status,
            "acknowledged_at": self.acknowledged_at.isoformat()
                if self.acknowledged_at else None,
            "resolved_at": self.resolved_at.isoformat()
                if self.resolved_at else None,
        }
