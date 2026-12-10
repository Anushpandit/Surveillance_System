"""CRUD helpers for persisted system settings."""

import threading
import time

from sqlalchemy.orm import Session

from backend.config import settings as app_settings
from backend.database.system_settings_model import (
    DEFAULT_COOLDOWN_BY_TYPE,
    DEFAULT_NOTIFY_BY_TYPE,
    SystemSettingsModel,
)

# Short-TTL process-local cache so hot paths (debouncer, alert gating) do not
# open a DB session per detection. Bounded staleness is acceptable here.
_CACHE_TTL_SECONDS = 15.0
_cache_lock = threading.Lock()
_cache_maps: tuple[dict, dict] | None = None
_cache_at = 0.0


def invalidate_settings_cache() -> None:
    """Drop the cached settings maps (called after every settings write)."""

    global _cache_maps, _cache_at
    with _cache_lock:
        _cache_maps, _cache_at = None, 0.0


def _settings_maps(db: Session) -> tuple[dict, dict]:
    """Return (cooldown_by_type, notify_by_type), preferring the TTL cache."""

    global _cache_maps, _cache_at
    now = time.time()
    with _cache_lock:
        if _cache_maps is not None and now - _cache_at < _CACHE_TTL_SECONDS:
            return _cache_maps
    row = get_settings(db)
    maps = (dict(row.cooldown_by_type or {}), dict(row.notify_by_type or {}))
    with _cache_lock:
        _cache_maps, _cache_at = maps, time.time()
    return maps


def get_settings(db: Session) -> SystemSettingsModel:
    """Get or initialize the single settings row."""

    row = db.query(SystemSettingsModel).filter(SystemSettingsModel.id == 1).first()
    if row is None:
        row = SystemSettingsModel(
            id=1,
            cooldown_by_type=dict(DEFAULT_COOLDOWN_BY_TYPE),
            notify_by_type=dict(DEFAULT_NOTIFY_BY_TYPE),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def update_settings(
    db: Session,
    cooldown_by_type: dict | None = None,
    notify_by_type: dict | None = None,
) -> SystemSettingsModel:
    """Merge and persist supplied settings fields."""

    row = get_settings(db)
    if cooldown_by_type is not None:
        values = dict(row.cooldown_by_type or {})
        values.update(cooldown_by_type)
        row.cooldown_by_type = values
    if notify_by_type is not None:
        values = dict(row.notify_by_type or {})
        values.update(notify_by_type)
        row.notify_by_type = values
    db.commit()
    db.refresh(row)
    invalidate_settings_cache()
    return row


def get_cooldown_map(db: Session) -> dict:
    """Return the full {event_type: cooldown} map (TTL-cached)."""

    return _settings_maps(db)[0]


def get_cooldown_for_type(db: Session, event_type: str) -> int:
    """Return the configured cooldown for one threat type."""

    cooldowns = _settings_maps(db)[0]
    return int(cooldowns.get(event_type, app_settings.ALERT_COOLDOWN_SECONDS))


def is_notification_enabled(db: Session, event_type: str) -> bool:
    """Return whether Telegram notifications are enabled for a threat type."""

    notify = _settings_maps(db)[1]
    return bool(notify.get(event_type, True))
