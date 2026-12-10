"""Process-wide lazy singleton for the expensive detection models.

``DetectorManager`` loads several YOLO models; it is created on first use so
application startup stays fast. Both the HTTP layer and the camera worker
threads must share the same instance — importing it from here avoids a
circular import with ``backend.app``.
"""
import threading
from pathlib import Path

from backend.config import settings
from backend.detection.detector_manager import DetectorManager

_manager = None
_lock = threading.Lock()

# Custom weight locations per detector (mirrors the detectors' load logic).
EXPECTED_WEIGHTS = {
    "fire_smoke": settings.MODELS_DIR / "fire_smoke.pt",
    "weapon": settings.WEAPON_MODEL_PATH,
    "violence": settings.MODELS_DIR / "violence.pt",
    "accident": settings.ACCIDENT_MODEL_PATH,
}


def get_detector_manager() -> DetectorManager:
    """Load the expensive detection models once, on first use."""
    global _manager
    with _lock:
        if _manager is None:
            _manager = DetectorManager()
        return _manager


def detector_status() -> dict:
    """Report detector availability without forcing model loading.

    Weight presence can be reported cheaply from the filesystem; runtime
    availability/mode is included once the manager has been initialised.
    """
    runtime = _manager.status() if _manager is not None else {}
    detectors = {}
    for name, path in EXPECTED_WEIGHTS.items():
        info = {
            "custom_weights": str(Path(path)),
            "weights_present": Path(path).exists(),
        }
        info.update(runtime.get(name, {"available": None, "mode": "not loaded"}))
        detectors[name] = info
    return {"initialized": _manager is not None, "detectors": detectors}
