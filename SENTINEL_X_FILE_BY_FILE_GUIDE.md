# SENTINEL-X — File-by-File Guide

Responsibilities, classes/functions and dependency flow.
Updated post-remediation (see `SENTINEL_X_POST_REMEDIATION_REPORT.md`).

## Root

| File | Responsibility |
|---|---|
| `backend/app.py` | **Composition root** — creates the `FastAPI` app, cache middleware, HTML pages, `/health`, `/config-check` (admin), `/api/detectors` (admin), `/api/media/{folder}/{file}` (authenticated), `/video_feed`, `/stop_webcam`, `/upload`, `/uploads`, `/video_feed/uploaded/{name}`; registers `EventManager` listeners; `startup` → `init_db()` + active-camera workers; `shutdown` → `stop_all()` + webcam release |
| `backend/config.py` | `Settings` (env): **`_load_jwt_secret()`** — aborts boot if `JWT_SECRET_KEY` missing/placeholder/<32; thresholds, paths, `DATABASE_URL`, Telegram, `DEBUG` |
| `requirements.txt` | fastapi, uvicorn, jinja2, opencv, ultralytics, torch, numpy, pillow, sqlalchemy, requests, python-dotenv, bcrypt, python-jose, email-validator, fpdf2 (`aiofiles`, `python-telegram-bot`, `PIL` installed but unused directly) |
| `yolo11n.pt` | Stock YOLO (only used by **enabled** detectors) |
| `surveillance.db` | SQLite (gitignored; WAL active — `.db-wal`/`.db-shm` ignored) |

## `backend/auth/`

| File | Contents |
|---|---|
| `models.py` | `UserRole` (enum `admin`/`viewer`), `UserModel` → `users` table (unique username/email, bcrypt `hashed_password`, `role`, `is_active`, `reset_token`+expiry) |
| `schemas.py` | Pydantic: `UserRegister` (username/email/password), `Token`, `UserResponse`, reset payloads |
| `security.py` | `create_access_token` (sub/role + `exp`/`iat`/`iss`), `decode_access_token` (**requires** `exp`/`iat`/`iss` + issuer `sentinel-x`, HS256), `hash_password`/`verify_password` (bcrypt) |
| `dependencies.py` | `get_current_user` (Bearer→JWT→active user), `get_current_user_media` (**header OR `?access_token=`** — for `<img>`), `require_admin` |
| `routes.py` | `/auth/register` (201), `/auth/login` (OAuth2 form → JWT), `/auth/me`, `/auth/password-reset/request|confirm` (**log-only**, no real send), `/auth/users/{id}/role` and `DELETE` (admin) |
| `crud.py` (auth) | `create_user`, `authenticate_user` (looks up by **username**), reset-token helpers |

## `backend/database/`

| File | Contents |
|---|---|
| `database.py` | `engine`/`SessionLocal`/`Base`/`get_db`; **SQLite pragmas per connection**: `journal_mode=WAL`, `busy_timeout=15000`, `synchronous=NORMAL`, timeout 15s; `_migrate_events_table()` — additive `ALTER TABLE` + `CREATE INDEX IF NOT EXISTS`; `init_db()` |
| `models.py` | `EventModel` (`events`: type, label, confidence, timestamp, source, screenshot_path, reviewed, is_false_positive, **severity, status, acknowledged_at, resolved_at**, created_at; indexes `type+timestamp`, `event_type`, `timestamp`, `status`) · `NotificationModel` (`notification_ledger`: event_id, channel, recipient, status `pending/sent/failed/skipped`, attempts, last_error, created_at, sent_at, acknowledged_at) |
| `crud.py` | `severity_for(type,conf)` (deterministic map), `create_event`, `get_event_by_id`, `get_events`/`count_events` (shared filters `_apply_event_filters` — type, dates, confidence, reviewed, source, **status, severity**), `get_distinct_sources`, `mark_reviewed`, `acknowledge_event` (idempotent + `_acknowledge_notifications`), `resolve_event`, `delete_event`, `get_notifications_for_event`, counts |
| `routes.py` | Router `/api/events`: paged+filtered list, `/{id}` detail, `/review`, `/acknowledge`, `/resolve`, `/notifications`, `DELETE` (admin), `/sources`, `/analytics/by-type`, `/export` (csv/pdf — fpdf2), `/maintenance/*` (admin) |
| `db_listener.py` | `save_event_to_db` — persists and **propagates `event.event_id`** |
| `camera_model.py`/`camera_crud.py`/`camera_routes.py` | `cameras` (name, source, active, created_at); CRUD + `PATCH /{id}/active` + `GET /{id}/feed` (MJPEG via `CameraStreamManager`, media-token auth) |
| `system_settings_*` | `system_settings` (single row id=1: `cooldown_by_type`, `notify_by_type` JSON); **15s TTL cache** (`_settings_maps`, `invalidate_settings_cache` in `update_settings`); `GET`/`PATCH /api/settings/` |
| `retention.py` | Retention cleanup (admin, manual) |
| `export.py` | CSV/PDF of filtered events |

## `backend/detection/`

| File | Contents |
|---|---|
| `base_detector.py` | `Detection` dataclass (event_type, confidence, bbox, label) + `BaseDetector` (`detect`, `draw_detections`, per-type color) |
| `detector_manager.py` | `DetectorManager` — instantiates the 4 detectors; `detect_all(frame)` concatenates results + **arbitration** (strong weapon hides accident; broad accident >25% frame & conf≥0.55 beats weak weapon); `draw_all` annotates boxes |
| `accident_detector.py` | Active **heuristic** (not a trained model); `available=True`, `mode="heuristic"` |
| `fire_smoke_detector.py` | Custom YOLO `backend/models/fire_smoke.pt` — **absent** → `available=False`, `detect()` returns `[]`, no stock load |
| `weapon_detector.py` | `data/Weapon_detect/best.pt` — **absent** → inert (own threshold 0.0015) |
| `violence_detector.py` | **Stub** — `available=False`, `mode="stub"`, always `[]` |
| `shared.py` | Process-wide singletons `get_detector_manager()`/`detector_status()` (lazy, locked) — avoids circular import between `app.py` and `video_stream.py` |

## `backend/events/`

| File | Contents |
|---|---|
| `event.py` | `SecurityEvent` dataclass (+ `event_id` post-persist) |
| `event_manager.py` | `process_detections(frame, dets, source)`: per-type cooldown (map fetched **once per batch** via `get_cooldown_map`), `Debouncer.should_fire` → screenshot → `SecurityEvent` → `_notify_listeners` (sequential, per-listener exception isolation) |
| `debouncer.py` | `(source,type)→last_fire` map; **eviction** of keys older than the largest seen cooldown once >512 entries |
| `shared.py` | `get_event_manager()` singleton |

## `backend/telegram_bot/`

| File | Contents |
|---|---|
| `alert_sender.py` | `send_telegram_alert(event)` (listener) = **non-blocking**: checks `notify_by_type` (cached), `_is_configured`, per-`event_id` dedup → writes `pending` ledger row → `put_nowait` into `_send_queue` (max 200) → returns. `_send_worker` (lazy daemon) → `_deliver(id)`: up to 3 attempts (`_send_photo`/`_send_text` via `requests`→`api.telegram.org`), records `sent`/`failed`+`last_error`. `_mark_failed` for full queue. `send_test_message()` manual check |

## `backend/utils/`

| File | Contents |
|---|---|
| `video_stream.py` | `VideoStream` (cv2 locked, `read()`→(ok,frame,should_process) every FRAME_SKIP); **`MonitoredSource`** — thread owns the capture: detect → process_detections → JPEG-encode once → broadcast `_cond` to N subscribers; reconnect via `_reconnect_attempts`/`_reconnect_delay`; `stop()` sets flag (no join). `WebcamManager`/`CameraStreamManager` — workers per source, `stop_all()` |
| `upload_handler.py` | Allowed extensions + **magic bytes** per format, 500 MB cap, uuid4 name, removes rejected file, rate-limit 10/60s per IP |
| `screenshot.py` | `save_screenshot(frame, type)` → `static/screenshots/` |

## `backend/processing_loop.py`
Orphaned headless runner — **not used** by the app; editing it has no effect.

## `frontend/`

| File | Contents |
|---|---|
| `templates/index.html` `/login` `/register` `/dashboard` | Jinja pages; dashboard = SPA-ish (tabs: monitoring, history, cameras, settings) |
| `static/js/auth.js` | `Auth.fetch()` — injects `Authorization: Bearer <jwt>` from localStorage; 401 → redirect `/login` |
| `static/js/dashboard.js` | Local state + `Auth.fetch`; appends `?access_token=` to `<img>`/`<video>`; Review/Ack/Resolve/Delete buttons; detail modal; camera CRUD + `<img>` feed |
| `static/css/style.css` | Light/dark theme (localStorage), badges, layout |

## `tests/`
| `tests/test_critical_workflows.py` | 28 unittest+TestClient cases on temp DB: auth (forged/expired/valid), media 401/404/traversal, uploads (valid/fake/corrupt/empty/ext), lifecycle (defaults/ack/resolve/idempotent/filter/404), ledger (skipped/sent/failed/history), debouncer, `/api/detectors` RBAC |

## Dependency flow
```
Browser ──► app.py (FastAPI)
            ├─ auth/* (JWT→user)
            ├─ upload → utils/upload_handler → VideoStream(file) → MonitoredSource
            ├─ cameras_routes → CameraStreamManager → MonitoredSource
            └─ video_feed → WebcamManager → MonitoredSource
MonitoredSource ──► detection/shared.get_detector_manager() → detect_all
                 ──► events/shared.get_event_manager() → Debouncer → screenshot
                     └─ listeners: log | db_listener→events | alert_sender→ledger→queue→worker→Telegram
Routes /api/events|settings|cameras ──► crud ──► SessionLocal ──► SQLite (WAL)
```
