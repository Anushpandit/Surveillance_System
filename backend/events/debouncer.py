"""Thread-safe cooldown tracking for confirmed events."""

import threading
import time
from typing import Dict, Optional, Tuple

from backend.config import settings


class Debouncer:
    def __init__(self, cooldown_seconds: Optional[int] = None):
        self.cooldown_seconds = (
            cooldown_seconds
            if cooldown_seconds is not None
            else settings.ALERT_COOLDOWN_SECONDS
        )
        self._last_fired: Dict[Tuple[str, str], float] = {}
        self._lock = threading.Lock()
        # Largest cooldown seen; entries older than this can never block a
        # future check and are evicted to keep the map bounded.
        self._evict_horizon = float(self.cooldown_seconds)
        self._evict_threshold = 512

    def should_fire(
        self, source: str, event_type: str, cooldown_seconds: Optional[int] = None
    ) -> bool:
        """Return whether an event is outside its configured cooldown."""
        cooldown = (
            self.cooldown_seconds if cooldown_seconds is None else cooldown_seconds
        )
        key = (source, event_type)
        now = time.time()
        with self._lock:
            self._evict_horizon = max(self._evict_horizon, float(cooldown))
            if len(self._last_fired) > self._evict_threshold:
                cutoff = now - self._evict_horizon
                for old_key in [
                    k for k, t in self._last_fired.items() if t < cutoff
                ]:
                    del self._last_fired[old_key]
            last_time = self._last_fired.get(key, 0.0)
            if now - last_time < cooldown:
                return False
            self._last_fired[key] = now
            return True

    def time_until_next_allowed(self, source: str, event_type: str) -> float:
        with self._lock:
            last_time = self._last_fired.get((source, event_type), 0.0)
            return max(0.0, self.cooldown_seconds - (time.time() - last_time))

    def reset(self, source: Optional[str] = None, event_type: Optional[str] = None):
        with self._lock:
            if source is None and event_type is None:
                self._last_fired.clear()
                return
            keys = [
                key for key in self._last_fired
                if (source is None or key[0] == source)
                and (event_type is None or key[1] == event_type)
            ]
            for key in keys:
                del self._last_fired[key]
