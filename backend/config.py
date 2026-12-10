"""
Centralized configuration for the surveillance system.
All other modules should import settings from here instead of
reading os.environ directly, so config stays in one place.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file from project root
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# Secrets that must never be accepted as a JWT signing key.  Includes every
# placeholder shipped in .env.example and older versions of this project.
_INSECURE_JWT_SECRETS = {
    "",
    "CHANGE_ME_IN_PRODUCTION",
    "CHANGE_ME_IN_PRODUCTION_dev_only_secret",
    "your-secret-key",
    "your_secret_key_here",
    "secret",
    "changeme",
}
JWT_SECRET_MIN_LENGTH = 32


def _load_jwt_secret() -> str:
    """Return a validated JWT signing secret or abort startup.

    The application must never run with a missing, placeholder, or weak
    signing key: any such key lets anyone forge admin tokens, which is worse
    than refusing to boot.
    """
    secret = os.getenv("JWT_SECRET_KEY", "")
    if secret in _INSECURE_JWT_SECRETS:
        raise RuntimeError(
            "JWT_SECRET_KEY is missing or set to an insecure placeholder. "
            "Set a strong random secret (>= 32 characters) in .env, e.g. "
            'python -c "import secrets; print(secrets.token_hex(32))"'
        )
    if len(secret) < JWT_SECRET_MIN_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET_KEY is too short "
            f"({len(secret)} chars; minimum {JWT_SECRET_MIN_LENGTH})."
        )
    return secret


class Settings:
    # --- Authentication ---
    JWT_SECRET_KEY: str = _load_jwt_secret()
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(
        os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 24)
    )
    PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = int(
        os.getenv("PASSWORD_RESET_TOKEN_EXPIRE_MINUTES", 30)
    )

    # --- Telegram ---
    TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    TELEGRAM_CHAT_ID: str = os.getenv("TELEGRAM_CHAT_ID", "")

    # --- Database ---
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./surveillance.db")

    # --- Detection ---
    CONFIDENCE_THRESHOLD: float = float(os.getenv("CONFIDENCE_THRESHOLD", 0.6))
    # Keep a low candidate threshold so weapon evidence can disambiguate
    # accident-model false positives.  Event/Telegram filtering uses the
    # separate alert threshold below.
    WEAPON_CONFIDENCE_THRESHOLD: float = float(
        os.getenv("WEAPON_CONFIDENCE_THRESHOLD", 0.0015)
    )
    WEAPON_ALERT_CONFIDENCE_THRESHOLD: float = float(
        os.getenv("WEAPON_ALERT_CONFIDENCE_THRESHOLD", 0.015)
    )
    # The accident model is trained on a harder, scene-level dataset and
    # commonly produces useful detections just below the global threshold.
    ACCIDENT_CONFIDENCE_THRESHOLD: float = float(
        os.getenv("ACCIDENT_CONFIDENCE_THRESHOLD", 0.5)
    )
    FRAME_SKIP: int = int(os.getenv("FRAME_SKIP", 5))
    ALERT_COOLDOWN_SECONDS: int = int(os.getenv("ALERT_COOLDOWN_SECONDS", 45))

    # --- Trained detection models ---
    # Keep the accident model configurable so deployments can provide a
    # different weights file without changing application code.
    ACCIDENT_MODEL_PATH: Path = Path(
        os.getenv(
            "ACCIDENT_MODEL_PATH",
            str(
                BASE_DIR
                / "data"
                / "Accident_detect"
                / "best.pt"
            ),
        )
    ).expanduser()

    # The weapon dataset is a single-class YOLO detector (`weapon`).
    # Keep the path configurable so deployments can provide refreshed weights.
    WEAPON_MODEL_PATH: Path = Path(
        os.getenv(
            "WEAPON_MODEL_PATH",
            str(BASE_DIR / "data" / "Weapon_detect" / "best.pt"),
        )
    ).expanduser()

    # --- App ---
    APP_HOST: str = os.getenv("APP_HOST", "0.0.0.0")
    APP_PORT: int = int(os.getenv("APP_PORT", 8000))
    DEBUG: bool = os.getenv("DEBUG", "True").lower() == "true"

    # --- Paths ---
    BASE_DIR: Path = BASE_DIR
    MODELS_DIR: Path = BASE_DIR / "backend" / "models"
    SCREENSHOTS_DIR: Path = BASE_DIR / "static" / "screenshots"
    UPLOADS_DIR: Path = BASE_DIR / "static" / "uploads"

    # Threat types the system recognizes (used across detection, DB, dashboard)
    THREAT_TYPES = ["fire", "smoke", "weapon", "violence", "accident"]


settings = Settings()

# Ensure required directories exist at startup
settings.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
settings.UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
settings.MODELS_DIR.mkdir(parents=True, exist_ok=True)
