"""Validate and save uploaded media files."""
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path

from fastapi import UploadFile, HTTPException

from backend.config import settings

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm"}
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
ALLOWED_EXTENSIONS = ALLOWED_VIDEO_EXTENSIONS | ALLOWED_IMAGE_EXTENSIONS
MAX_FILE_SIZE_MB = 500

# ---------------------------------------------------------------------------
# Upload rate limiting (per-client, in-memory sliding window)
# ---------------------------------------------------------------------------
UPLOAD_RATE_LIMIT_MAX = 10          # uploads allowed per window
UPLOAD_RATE_LIMIT_WINDOW_SEC = 60   # window length in seconds
_upload_log: dict[str, deque] = defaultdict(deque)


def enforce_upload_rate_limit(client_key: str) -> None:
    """Reject clients that exceed the per-window upload allowance."""
    now = time.time()
    timestamps = _upload_log[client_key]
    while timestamps and now - timestamps[0] > UPLOAD_RATE_LIMIT_WINDOW_SEC:
        timestamps.popleft()
    if len(timestamps) >= UPLOAD_RATE_LIMIT_MAX:
        raise HTTPException(
            status_code=429, detail="Too many uploads. Please try again later."
        )
    timestamps.append(now)


# ---------------------------------------------------------------------------
# Content (magic-byte) validation
#
# Extension checks alone let arbitrary content — including executables — be
# stored. The first bytes of each allowed container are verified against its
# known signature before anything is written to disk.
# ---------------------------------------------------------------------------

def _is_riff(header: bytes, fourcc: bytes) -> bool:
    return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == fourcc


def _is_bmff(header: bytes) -> bool:
    # ISO Base Media File Format: size(4) + "ftyp" + brand
    return len(header) >= 12 and header[4:8] == b"ftyp"


def _is_valid_content(ext: str, header: bytes) -> bool:
    if ext in {".jpg", ".jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if ext == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext == ".bmp":
        return header.startswith(b"BM")
    if ext == ".webp":
        return _is_riff(header, b"WEBP")
    if ext in {".mp4", ".mov"}:
        return _is_bmff(header)
    if ext == ".avi":
        return _is_riff(header, b"AVI ")
    if ext in {".mkv", ".webm"}:
        # EBML header shared by Matroska and WebM
        return header.startswith(b"\x1a\x45\xdf\xa3")
    return False


async def save_uploaded_file(file: UploadFile) -> str:
    """
    Validates and saves an uploaded video or image to static/uploads/.
    Returns the saved filename (not full path).
    Raises HTTPException on invalid type, content, or size; removes any
    partially written file on failure so no orphans remain.
    """
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}",
        )

    # Generate a unique filename to avoid collisions/overwrites
    safe_filename = f"{uuid.uuid4().hex}{ext}"
    destination = settings.UPLOADS_DIR / safe_filename

    size_bytes = 0
    max_bytes = MAX_FILE_SIZE_MB * 1024 * 1024

    # Read the first chunk separately so the magic bytes can be validated
    # before any content reaches the filesystem.
    first_chunk = await file.read(1024 * 1024)
    if not first_chunk:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")
    if not _is_valid_content(ext, first_chunk[:64]):
        raise HTTPException(
            status_code=400,
            detail=f"File content does not match a supported '{ext}' media format.",
        )

    with open(destination, "wb") as out_file:
        try:
            chunk = first_chunk
            while chunk:
                size_bytes += len(chunk)
                if size_bytes > max_bytes:
                    raise HTTPException(
                        status_code=400,
                        detail=f"File too large. Max size is {MAX_FILE_SIZE_MB}MB.",
                    )
                out_file.write(chunk)
                chunk = await file.read(1024 * 1024)
        except Exception:
            out_file.close()
            destination.unlink(missing_ok=True)
            raise

    if size_bytes == 0:
        destination.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    return safe_filename


def list_uploaded_files() -> list[str]:
    """Return supported uploaded video and image filenames."""
    if not settings.UPLOADS_DIR.exists():
        return []
    return sorted(
        f.name for f in settings.UPLOADS_DIR.iterdir()
        if f.is_file() and f.suffix.lower() in ALLOWED_EXTENSIONS
    )


# Backwards-compatible aliases for callers using the original video names.
save_uploaded_video = save_uploaded_file
list_uploaded_videos = list_uploaded_files
