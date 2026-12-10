"""Phase 5: Centralized CRUD operations for security events."""

from datetime import datetime, timezone

from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from backend.database.models import EventModel, NotificationModel
from backend.events.event import SecurityEvent

# Base severity per threat type; high-confidence detections bump to critical.
SEVERITY_BY_TYPE = {
    "weapon": "critical",
    "fire": "high",
    "accident": "high",
    "violence": "high",
    "smoke": "medium",
}
EVENT_STATUSES = {"new", "acknowledged", "resolved"}


def severity_for(event_type: str, confidence: float) -> str:
    """Deterministic severity mapping for a detected event."""
    base = SEVERITY_BY_TYPE.get(event_type, "medium")
    if base != "critical" and confidence >= 0.9:
        return "critical"
    return base


def create_event(db: Session, event: SecurityEvent) -> EventModel:
    """Persist a ``SecurityEvent`` and return the refreshed database row."""

    db_event = EventModel(
        event_type=event.event_type,
        label=event.label,
        confidence=event.confidence,
        timestamp=event.timestamp,
        source=event.source,
        screenshot_path=event.screenshot_path,
        reviewed=False,
        is_false_positive=False,
        severity=severity_for(event.event_type, event.confidence),
        status="new",
    )
    try:
        db.add(db_event)
        db.commit()
        db.refresh(db_event)
    except Exception:
        db.rollback()
        raise
    return db_event


def get_event_by_id(db: Session, event_id: int) -> EventModel | None:
    """Return one event by ID, or ``None`` when it does not exist."""

    return db.query(EventModel).filter(EventModel.id == event_id).first()


def _apply_event_filters(
    query,
    event_type: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    min_confidence: float | None = None,
    max_confidence: float | None = None,
    reviewed: bool | None = None,
    source: str | None = None,
    status: str | None = None,
    severity: str | None = None,
):
    """Shared filter builder used by both list and count queries."""
    if event_type is not None:
        query = query.filter(EventModel.event_type == event_type)
    if start_date is not None:
        query = query.filter(EventModel.timestamp >= start_date)
    if end_date is not None:
        query = query.filter(EventModel.timestamp <= end_date)
    if min_confidence is not None:
        query = query.filter(EventModel.confidence >= min_confidence)
    if max_confidence is not None:
        query = query.filter(EventModel.confidence <= max_confidence)
    if reviewed is not None:
        query = query.filter(EventModel.reviewed == reviewed)
    if source is not None:
        query = query.filter(EventModel.source == source)
    if status is not None:
        query = query.filter(EventModel.status == status)
    if severity is not None:
        query = query.filter(EventModel.severity == severity)
    return query


def get_events(
    db: Session,
    event_type: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    min_confidence: float | None = None,
    max_confidence: float | None = None,
    reviewed: bool | None = None,
    source: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> list[EventModel]:
    """Return newest-first events matching all supplied filters."""

    query = _apply_event_filters(
        db.query(EventModel), event_type, start_date, end_date,
        min_confidence, max_confidence, reviewed, source, status, severity,
    )
    return query.order_by(desc(EventModel.timestamp)).offset(skip).limit(limit).all()


def count_events(
    db: Session,
    event_type: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    min_confidence: float | None = None,
    max_confidence: float | None = None,
    reviewed: bool | None = None,
    source: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> int:
    """Count persisted events using the same filters as ``get_events``."""

    query = _apply_event_filters(
        db.query(EventModel), event_type, start_date, end_date,
        min_confidence, max_confidence, reviewed, source, status, severity,
    )
    return query.count()


def get_distinct_sources(db: Session) -> list[str]:
    """Return sorted camera and upload sources represented in event history."""

    rows = db.query(EventModel.source).distinct().all()
    return sorted(row[0] for row in rows if row[0])


def mark_reviewed(
    db: Session,
    event_id: int,
    is_false_positive: bool = False,
) -> EventModel | None:
    """Mark an event as reviewed and optionally as a false positive."""

    db_event = get_event_by_id(db, event_id)
    if db_event is None:
        return None
    db_event.reviewed = True
    db_event.is_false_positive = is_false_positive
    try:
        db.commit()
        db.refresh(db_event)
    except Exception:
        db.rollback()
        raise
    return db_event


def acknowledge_event(db: Session, event_id: int) -> EventModel | None:
    """Move an event to ``acknowledged``. Idempotent no-op otherwise."""
    db_event = get_event_by_id(db, event_id)
    if db_event is None:
        return None
    if db_event.status == "new":
        db_event.status = "acknowledged"
        db_event.acknowledged_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(db_event)
        _acknowledge_notifications(db, event_id, db_event.acknowledged_at)
    return db_event


def _acknowledge_notifications(db: Session, event_id: int, when: datetime) -> None:
    """Stamp incident acknowledgement onto its sent/pending notifications."""

    db.query(NotificationModel).filter(
        NotificationModel.event_id == event_id,
        NotificationModel.acknowledged_at.is_(None),
    ).update({"acknowledged_at": when}, synchronize_session=False)
    db.commit()


def get_notifications_for_event(
    db: Session, event_id: int
) -> list["NotificationModel"]:
    """Return the notification ledger rows for one incident, newest first."""

    return (
        db.query(NotificationModel)
        .filter(NotificationModel.event_id == event_id)
        .order_by(desc(NotificationModel.created_at))
        .all()
    )


def resolve_event(db: Session, event_id: int) -> EventModel | None:
    """Move an event to ``resolved`` (implies acknowledgement). Idempotent."""
    db_event = get_event_by_id(db, event_id)
    if db_event is None:
        return None
    if db_event.status != "resolved":
        now = datetime.now(timezone.utc)
        if db_event.status == "new":
            db_event.acknowledged_at = now
        db_event.status = "resolved"
        db_event.resolved_at = now
        db.commit()
        db.refresh(db_event)
    return db_event


def delete_event(db: Session, event_id: int) -> bool:
    """Delete an event record and return whether a row was deleted."""

    db_event = get_event_by_id(db, event_id)
    if db_event is None:
        return False
    try:
        db.delete(db_event)
        db.commit()
    except Exception:
        db.rollback()
        raise
    return True


def get_event_counts_by_type(
    db: Session,
    start_date: datetime | None = None,
) -> dict[str, int]:
    """Return event counts grouped by event type for dashboard analytics."""

    query = db.query(EventModel.event_type, func.count(EventModel.id))
    if start_date is not None:
        query = query.filter(EventModel.timestamp >= start_date)
    results = query.group_by(EventModel.event_type).all()
    return {event_type: count for event_type, count in results}
