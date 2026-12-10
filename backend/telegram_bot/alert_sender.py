"""Telegram alert delivery for confirmed security events.

Delivery is non-blocking: the event listener records a ``pending`` row in the
``notification_ledger`` table and enqueues it; a daemon worker performs the
HTTP send with bounded retries and records the final ``sent``/``failed``
outcome (plus attempt count and last error) back into the ledger.
"""

import logging
import queue
import threading
import time
from pathlib import Path

import requests

from backend.config import settings
from backend.events.event import SecurityEvent

logger = logging.getLogger(__name__)

TELEGRAM_API_BASE = "https://api.telegram.org"
REQUEST_TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 2
_QUEUE_MAXSIZE = 200

_send_queue: "queue.Queue[int]" = queue.Queue(maxsize=_QUEUE_MAXSIZE)
_worker_lock = threading.Lock()
_worker_started = False

EVENT_EMOJI = {
    "fire": "🔥",
    "smoke": "💨",
    "weapon": "🔫",
    "violence": "⚠️",
    "accident": "🚗",
}


class TelegramConfigError(Exception):
    """Raised when Telegram configuration is missing or invalid."""


def _build_caption(event: SecurityEvent) -> str:
    emoji = EVENT_EMOJI.get(event.event_type, "🚨")
    label_line = f"\nDetail: {event.label}" if event.label else ""
    incident_line = f"\nIncident: #{event.event_id}" if event.event_id else ""
    return (
        f"{emoji} *THREAT DETECTED: {event.event_type.upper()}*\n"
        f"Confidence: {event.confidence:.0%}\n"
        f"Time: {event.timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"Source: {event.source}"
        f"{label_line}"
        f"{incident_line}"
    )


def _has_active_notification(event_id: int | None) -> bool:
    """Dedup guard: True when this incident already has a pending/sent alert."""

    if event_id is None:
        return False
    from backend.database.database import SessionLocal
    from backend.database.models import NotificationModel

    db = SessionLocal()
    try:
        return (
            db.query(NotificationModel)
            .filter(
                NotificationModel.event_id == event_id,
                NotificationModel.channel == "telegram",
                NotificationModel.status.in_(["pending", "sent"]),
            )
            .first()
            is not None
        )
    finally:
        db.close()


def _is_configured() -> bool:
    return bool(
        settings.TELEGRAM_BOT_TOKEN
        and settings.TELEGRAM_BOT_TOKEN != "your_bot_token_here"
        and settings.TELEGRAM_CHAT_ID
        and settings.TELEGRAM_CHAT_ID != "your_chat_id_here"
    )


def _is_notification_enabled_for(event_type: str) -> bool:
    """Read the per-threat Telegram preference with an enabled fallback."""

    try:
        from backend.database.database import SessionLocal
        from backend.database.system_settings_crud import is_notification_enabled

        db = SessionLocal()
        try:
            return is_notification_enabled(db, event_type)
        finally:
            db.close()
    except Exception as exc:
        logger.warning(
            "[Telegram] Could not read notification preferences: %s; enabling by default.",
            exc,
        )
        return True


def _record_notification(event: SecurityEvent, status: str, error: str | None = None) -> int | None:
    """Insert a ledger row for this event's Telegram notification."""

    from backend.database.database import SessionLocal
    from backend.database.models import NotificationModel

    db = SessionLocal()
    try:
        row = NotificationModel(
            event_id=event.event_id,
            channel="telegram",
            recipient=str(settings.TELEGRAM_CHAT_ID or ""),
            status=status,
            last_error=error,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return row.id
    except Exception:
        db.rollback()
        logger.exception("[Telegram] Failed to write notification ledger row.")
        return None
    finally:
        db.close()


def _ensure_worker() -> None:
    global _worker_started
    with _worker_lock:
        if _worker_started:
            return
        thread = threading.Thread(
            target=_send_worker, name="telegram-alert-sender", daemon=True
        )
        thread.start()
        _worker_started = True


def send_telegram_alert(event: SecurityEvent) -> bool:
    """Queue a confirmed event for Telegram delivery — never blocks the pipeline.

    Returns True when a notification was generated (queued), False when it was
    skipped (disabled/unconfigured) or the queue/ledger could not accept it.
    Delivery outcome is tracked asynchronously in the notification ledger.
    """
    if not _is_notification_enabled_for(event.event_type):
        logger.info(
            "[Telegram] Notifications disabled for %s; skipping alert.",
            event.event_type,
        )
        _record_notification(event, "skipped", "notifications disabled for type")
        return False
    if not _is_configured():
        logger.warning(
            "[Telegram] Bot token or chat ID not configured; skipping %s alert.",
            event.event_type,
        )
        _record_notification(event, "skipped", "telegram not configured")
        return False
    if _has_active_notification(event.event_id):
        logger.info(
            "[Telegram] Incident %s already has a pending/sent alert; deduped.",
            event.event_id,
        )
        return True

    notification_id = _record_notification(event, "pending")
    if notification_id is None:
        return False
    _ensure_worker()
    try:
        _send_queue.put_nowait(notification_id)
    except queue.Full:
        logger.error(
            "[Telegram] Alert queue full (%d); marking notification %d failed.",
            _QUEUE_MAXSIZE,
            notification_id,
        )
        _mark_failed(notification_id, "alert queue full")
        return False
    return True


def _send_worker() -> None:
    """Drain the queue, delivering each queued notification with retries."""

    while True:
        notification_id = _send_queue.get()
        try:
            _deliver(notification_id)
        except Exception:
            logger.exception(
                "[Telegram] Worker error delivering notification %d.", notification_id
            )
        finally:
            _send_queue.task_done()


def _load_event_for(notification) -> SecurityEvent | None:
    """Rebuild a SecurityEvent from the persisted incident for caption/photo."""

    from backend.database.database import SessionLocal
    from backend.database.crud import get_event_by_id

    if notification.event_id is None:
        return None
    db = SessionLocal()
    try:
        row = get_event_by_id(db, notification.event_id)
        if row is None:
            return None
        return SecurityEvent(
            event_type=row.event_type,
            confidence=row.confidence,
            timestamp=row.timestamp,
            source=row.source,
            screenshot_path=row.screenshot_path or "",
            label=row.label or "",
            event_id=row.id,
        )
    finally:
        db.close()


def _mark_failed(notification_id: int, error: str) -> None:
    from backend.database.database import SessionLocal
    from backend.database.models import NotificationModel

    db = SessionLocal()
    try:
        row = db.get(NotificationModel, notification_id)
        if row is not None:
            row.status = "failed"
            row.last_error = error
            db.commit()
    except Exception:
        db.rollback()
        logger.exception("[Telegram] Could not mark notification %d failed.", notification_id)
    finally:
        db.close()


def _deliver(notification_id: int) -> None:
    """Attempt delivery of one queued notification; record the outcome."""

    from backend.database.database import SessionLocal
    from backend.database.models import NotificationModel

    db = SessionLocal()
    try:
        row = db.get(NotificationModel, notification_id)
        if row is None or row.status != "pending":
            return  # unknown or already settled (dedup safety)
        event = _load_event_for(row)
        if event is None:
            row.status = "failed"
            row.last_error = "linked event not found"
            db.commit()
            return
        caption = _build_caption(event)
        screenshot_path = (
            settings.SCREENSHOTS_DIR / event.screenshot_path
            if event.screenshot_path
            else None
        )

        last_error = None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            row.attempts = attempt
            db.commit()
            try:
                if screenshot_path and screenshot_path.exists():
                    success = _send_photo(screenshot_path, caption)
                else:
                    success = _send_text(caption)
                if success:
                    from datetime import datetime, timezone

                    row.status = "sent"
                    row.sent_at = datetime.now(timezone.utc)
                    row.last_error = None
                    db.commit()
                    logger.info(
                        "[Telegram] Notification %d sent (event %s, attempt %d).",
                        notification_id,
                        event.event_id,
                        attempt,
                    )
                    return
                last_error = "telegram API rejected the request"
            except (OSError, requests.exceptions.RequestException, ValueError) as exc:
                last_error = str(exc)[:500]
                logger.warning(
                    "[Telegram] Notification %d attempt %d/%d failed: %s",
                    notification_id,
                    attempt,
                    MAX_ATTEMPTS,
                    exc,
                )
            if attempt < MAX_ATTEMPTS:
                time.sleep(RETRY_DELAY_SECONDS)

        row.status = "failed"
        row.last_error = last_error
        db.commit()
        logger.error(
            "[Telegram] Notification %d failed after %d attempts: %s",
            notification_id,
            MAX_ATTEMPTS,
            last_error,
        )
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _send_photo(image_path: Path, caption: str) -> bool:
    url = f"{TELEGRAM_API_BASE}/bot{settings.TELEGRAM_BOT_TOKEN}/sendPhoto"
    with image_path.open("rb") as photo_file:
        response = requests.post(
            url,
            data={
                "chat_id": settings.TELEGRAM_CHAT_ID,
                "caption": caption,
                "parse_mode": "Markdown",
            },
            files={"photo": photo_file},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
    return _handle_response(response)


def _send_text(text: str) -> bool:
    url = f"{TELEGRAM_API_BASE}/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
    response = requests.post(
        url,
        data={
            "chat_id": settings.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "Markdown",
        },
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    return _handle_response(response)


def _handle_response(response: requests.Response) -> bool:
    if response.status_code == 200 and response.json().get("ok"):
        return True
    logger.error(
        "[Telegram] API returned an error; status %d, body: %s",
        response.status_code,
        response.text[:500],
    )
    return False


def send_test_message() -> bool:
    """Send a text-only test message using the configured bot credentials."""
    if not _is_configured():
        print("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set in .env")
        return False

    try:
        success = _send_text(
            "✅ Surveillance system test message — Telegram integration is working."
        )
        print(
            "✅ Test message sent successfully."
            if success
            else "❌ Telegram API rejected the message."
        )
        return success
    except (OSError, requests.exceptions.RequestException, ValueError) as exc:
        print(f"❌ Could not reach Telegram API: {exc}")
        return False
