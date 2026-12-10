"""
Phase 1 entrypoint.

Goal of this file at this stage: prove that FastAPI, static file serving,
templates, and config loading all work together — BEFORE any video/AI
code is added. Run this, hit the endpoints below, and confirm everything
responds correctly. Later phases will add video streaming, detection,
DB, and Telegram routes on top of this skeleton.
"""
import logging
import time
from fastapi import Depends, FastAPI, UploadFile, File, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from starlette.requests import Request

from backend.config import settings
from backend.auth.dependencies import get_current_user_media, require_admin
from backend.auth.models import UserModel
from backend.auth.routes import router as auth_router
from backend.database.database import init_db
from backend.database.db_listener import save_event_to_db
from backend.database.routes import router as events_router
from backend.database.settings_routes import router as settings_router
from backend.database.camera_routes import router as cameras_router
from backend.detection.shared import detector_status, get_detector_manager
from backend.events.shared import shared_event_manager as _event_manager
from backend.telegram_bot.alert_sender import send_telegram_alert
from backend.utils.video_stream import (
    CameraStreamManager,
    VideoStream,
    WebcamManager,
    resolve_source,
)
from backend.utils.upload_handler import (
    ALLOWED_IMAGE_EXTENSIONS,
    enforce_upload_rate_limit,
    save_uploaded_file,
    list_uploaded_files,
)

app = FastAPI(
    title="AI-Driven Intelligent Surveillance System",
    description="Real-time threat detection with Telegram alerts",
    version="0.1.0",
    # Interactive API docs expose the entire attack surface — only enable
    # them in development mode.
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
)

logging.basicConfig(level=logging.INFO)

# Frontend assets are public static files. Surveillance media (screenshots,
# uploads) is NOT mounted statically — it is served through the authenticated
# /api/media/ route below so evidence cannot be fetched anonymously.
app.mount(
    "/assets",
    StaticFiles(directory=str(settings.BASE_DIR / "frontend" / "static")),
    name="assets",
)

# Evidence media directories served through authenticated /api/media/ route.
_MEDIA_DIRS = {
    "screenshots": settings.SCREENSHOTS_DIR,
    "uploads": settings.UPLOADS_DIR,
}


@app.middleware("http")
async def disable_asset_cache(request: Request, call_next):
    """Ensure dashboard JavaScript changes are picked up immediately."""
    response = await call_next(request)
    if request.url.path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response

templates = Jinja2Templates(directory=str(settings.BASE_DIR / "frontend" / "templates"))


def log_security_event(event):
    print(
        f"[EVENT] {event.event_type} ({event.confidence:.2f}) "
        f"from {event.source} -> {event.screenshot_path}"
    )


_event_manager.add_listener(log_security_event)
_event_manager.add_listener(save_event_to_db)
_event_manager.add_listener(send_telegram_alert)


@app.on_event("startup")
def on_startup():
    """Initialize the database schema and start active camera monitoring."""
    init_db()
    _start_active_camera_workers()


@app.on_event("shutdown")
def on_shutdown():
    """Release camera and webcam capture resources on shutdown."""
    CameraStreamManager.stop_all()
    WebcamManager.release()


def _start_active_camera_workers():
    """Launch monitored workers for every active configured camera."""
    from backend.database.camera_crud import list_cameras
    from backend.database.database import SessionLocal

    db = SessionLocal()
    try:
        cameras = [c for c in list_cameras(db) if c.active]
    finally:
        db.close()
    for camera in cameras:
        try:
            CameraStreamManager.get_worker(
                camera.id,
                resolve_source(camera.source),
                source_label=camera.name or f"camera:{camera.id}",
                detector_manager=get_detector_manager(),
                event_manager=_event_manager,
            )
        except Exception as exc:
            print(f"[Cameras] Could not start camera {camera.id}: {exc}")


app.include_router(events_router)
app.include_router(auth_router)
app.include_router(settings_router)
app.include_router(cameras_router)


def processed_mjpeg_frames(stream, source: str, target_fps: float = None):
    """Read, optionally analyze, annotate, and encode a video stream."""
    detector_manager = get_detector_manager()
    frame_interval = 1.0 / target_fps if target_fps else 0.0
    while True:
        success, frame, should_process = stream.read()
        if not success:
            break

        if should_process:
            try:
                detections = detector_manager.detect_all(frame)
                if detections:
                    frame = detector_manager.draw_all(frame, detections)
                    _event_manager.process_detections(
                        frame,
                        detections,
                        source=source,
                        annotated_frame=frame,
                    )
            except Exception as exc:
                # Detection failure must not terminate the video stream.
                print(f"[Detection] Failed to process {source}: {exc}")

        import cv2
        ok, buffer = cv2.imencode(".jpg", frame)
        if not ok:
            continue
        yield (
            b"--frame\r\nContent-Type: image/jpeg\r\n\r\n"
            + buffer.tobytes() + b"\r\n"
        )
        if frame_interval:
            time.sleep(frame_interval)


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    """Phase 8 dashboard entry point."""
    return templates.TemplateResponse(request, "dashboard.html", {})


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", {})


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    return templates.TemplateResponse(request, "register.html", {})


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard_page(request: Request):
    return templates.TemplateResponse(request, "dashboard.html", {})


@app.get("/health")
async def health_check():
    """Simple health check — used later for monitoring/deployment."""
    return {"status": "ok"}


@app.get("/api/detectors")
async def detectors_status(_admin: UserModel = Depends(require_admin)):
    """Report each detector's weights, availability, and operating mode."""
    return detector_status()


@app.get("/config-check")
async def config_check(_admin: UserModel = Depends(require_admin)):
    """
    Verifies .env values are being read correctly.
    Does NOT expose the actual bot token — only whether it's set.
    """
    return {
        "database_url": settings.DATABASE_URL,
        "confidence_threshold": settings.CONFIDENCE_THRESHOLD,
        "weapon_confidence_threshold": settings.WEAPON_CONFIDENCE_THRESHOLD,
        "accident_confidence_threshold": settings.ACCIDENT_CONFIDENCE_THRESHOLD,
        "frame_skip": settings.FRAME_SKIP,
        "alert_cooldown_seconds": settings.ALERT_COOLDOWN_SECONDS,
        "threat_types": settings.THREAT_TYPES,
        "telegram_token_configured": bool(
            settings.TELEGRAM_BOT_TOKEN and settings.TELEGRAM_BOT_TOKEN != "your_bot_token_here"
        ),
        "telegram_chat_id_configured": bool(
            settings.TELEGRAM_CHAT_ID and settings.TELEGRAM_CHAT_ID != "your_chat_id_here"
        ),
        "detectors": detector_status()["detectors"],
    }


@app.get("/api/media/{folder}/{filename}")
async def serve_media(
    folder: str,
    filename: str,
    _user: UserModel = Depends(get_current_user_media),
):
    """Serve screenshots and uploaded media to authenticated users only.

    Accepts ``?access_token=``/``?token=`` so ``<img>``/``<video>`` tags can
    fetch evidence without custom headers.
    """
    base_dir = _MEDIA_DIRS.get(folder)
    if base_dir is None:
        raise HTTPException(status_code=404, detail="Media not found")
    path = (base_dir / filename).resolve()
    if not path.is_relative_to(base_dir.resolve()) or not path.is_file():
        raise HTTPException(status_code=404, detail="Media not found")
    return FileResponse(path)


@app.get("/video_feed")
async def video_feed(_user: UserModel = Depends(get_current_user_media)):
    """
    Live webcam MJPEG stream. Embed with:
        <img src="/video_feed">
    Uses a shared monitored webcam so all viewers watch the same
    broadcast frames and share one inference workload.
    """
    try:
        worker = WebcamManager.get_stream(
            source=0,
            detector_manager=get_detector_manager(),
            event_manager=_event_manager,
        )
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=f"Webcam unavailable: {e}")

    def stream_frames():
        try:
            yield from worker.subscribe()
        finally:
            # Closing/removing the <img> causes the request to disconnect.
            # Always release this client's camera lease in that case.
            WebcamManager.release_client(worker)

    return StreamingResponse(
        stream_frames(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.post("/stop_webcam")
async def stop_webcam(_user: UserModel = Depends(get_current_user_media)):
    """Immediately release the shared webcam device."""
    WebcamManager.release()
    _event_manager.debouncer.reset(source="webcam")
    return {"status": "stopped"}


@app.post("/upload")
async def upload_video(
    request: Request,
    file: UploadFile = File(...),
    _user: UserModel = Depends(get_current_user_media),
):
    """
    Accepts a video or image upload and returns a stream URL for it.
    """
    enforce_upload_rate_limit(request.client.host if request.client else "unknown")
    filename = await save_uploaded_file(file)
    return {"filename": filename, "stream_url": f"/video_feed/uploaded/{filename}"}


@app.get("/uploads")
async def uploads_list(_user: UserModel = Depends(get_current_user_media)):
    """Lists previously uploaded media available for analysis."""
    return {"files": list_uploaded_files()}


@app.get("/video_feed/uploaded/{filename}")
async def video_feed_uploaded(
    filename: str,
    _user: UserModel = Depends(get_current_user_media),
):
    """
    Streams a previously uploaded video file as MJPEG, throttled to a
    realistic playback rate (uploaded files would otherwise stream as
    fast as disk I/O allows, which is far faster than real-time).
    """
    filepath = settings.UPLOADS_DIR / filename

    # Prevent path traversal — only allow filenames actually inside UPLOADS_DIR
    if not filepath.resolve().is_relative_to(settings.UPLOADS_DIR.resolve()):
        raise HTTPException(status_code=400, detail="Invalid filename")
    if not filepath.exists():
        raise HTTPException(status_code=404, detail="Video not found")

    if filepath.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS:
        import cv2

        frame = cv2.imread(str(filepath))
        if frame is None:
            # Safari may upload an AVIF image while retaining a .jpg/.jpeg
            # filename. OpenCV cannot decode AVIF, but modern browsers can
            # display it directly, so preserve the original bytes.
            raw = filepath.read_bytes()
            if len(raw) >= 12 and raw[4:8] == b"ftyp" and b"avif" in raw[8:24]:
                return Response(content=raw, media_type="image/avif")
            raise HTTPException(status_code=400, detail="Could not read image")

        try:
            detections = get_detector_manager().detect_all(frame)
            if detections:
                frame = get_detector_manager().draw_all(frame, detections)
                _event_manager.process_detections(
                    frame,
                    detections,
                    source=filename,
                    annotated_frame=frame,
                )
        except Exception as exc:
            print(f"[Detection] Failed to process image {filename}: {exc}")

        ok, buffer = cv2.imencode(".jpg", frame)
        if not ok:
            raise HTTPException(status_code=500, detail="Could not encode image")
        return Response(content=buffer.tobytes(), media_type="image/jpeg")

    try:
        stream = VideoStream(source=str(filepath))
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=f"Could not open video: {e}")

    def stream_frames():
        try:
            yield from processed_mjpeg_frames(stream, source=filename, target_fps=25)
        finally:
            stream.release()

    return StreamingResponse(
        stream_frames(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.app:app",
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        reload=settings.DEBUG,
    )
