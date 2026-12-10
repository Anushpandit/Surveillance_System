# bot.md — Project Guide for AI Coding Agents

This file documents the **AI-Driven Intelligent Surveillance System** codebase
for AI coding agents (Antigravity, Windsurf, Cursor, Devin, etc.). Read it fully
before making any change. It describes the *actual* implementation, not the
aspirational design documents — where docs and code disagree, the code below is
correct.

---

## 1. Project Overview

A single-process **FastAPI** application that performs real-time threat
detection (fire, smoke, weapon, violence, accident) on webcam feeds, configured
cameras, uploaded videos, and uploaded images. Detected threats are debounced,
screenshotted, persisted to a database, and optionally pushed to Telegram.

- **Language:** Python 3.11 (a `venv/` already exists at the repo root).
- **Web framework:** FastAPI + Uvicorn + Jinja2 server-rendered templates.
- **Frontend:** No SPA framework. Plain HTML templates + hand-written
  vanilla JS + CSS served as static files. There is **no build step**.
- **CV/AI:** OpenCV for capture/encoding, Ultralytics YOLO (`yolo11n.pt` stock
  weights committed at the repo root) for detection.
- **Database:** SQLAlchemy 2.0 ORM; SQLite by default (`surveillance.db`).
- **Auth:** JWT bearer tokens (python-jose, HS256) + bcrypt password hashing.
- **Notifications:** Telegram Bot HTTP API via raw `requests` calls.

### Run commands

```bash
# Windows venv
venv\Scripts\activate
pip install -r requirements.txt

# Start server (canonical command)
python -m uvicorn backend.app:app --host 0.0.0.0 --port 8000

# Alternative (respects APP_HOST/APP_PORT/DEBUG from .env)
python -m backend.app
```

- Dashboard: `http://localhost:8000/` · API docs: `/docs` · Health: `/health`
- Telegram test: `python -c "from backend.telegram_bot.alert_sender import send_test_message; send_test_message()"`

There are **no tests, no linter config, no Alembic migrations, and no Docker
files** in the repository at this time.

---

## 2. Repository Layout (root)

```text
Surveillance_System/
├── backend/                  # All server-side Python code (see §4)
├── frontend/                 # Templates + static assets (see §3)
│   ├── templates/
│   ├── static/
│   ├── package-lock.json     # Stray empty lockfile — frontend has no npm deps
│   └── venv/                 # Stray duplicate virtualenv; use root venv/ only
├── static/
│   ├── screenshots/          # Event screenshot JPEGs written at runtime
│   └── uploads/              # User-uploaded videos/images (UUID filenames)
├── venv/                     # Canonical virtualenv (Python 3.11.9)
├── surveillance.db           # SQLite database (gitignored, auto-created)
├── yolo11n.pt                # Stock Ultralytics fallback weights (committed)
├── requirements.txt          # Pinned Python dependencies
├── .env / .env.example       # Environment configuration
├── README.md                 # User-facing quick start and API summary
├── Architecture.md           # Design doc — pipeline architecture
├── PRD.md                    # Product requirements
├── Rules.md                  # Intended coding standards (see caveat in §7)
├── design.md                 # UI/UX design-system spec
├── phases.md                 # Phase-based build log
├── memory.md                 # Running session log / project memory
└── bot.md                    # This file
```

Notes on strays: `frontend/package-lock.json` is an empty lockfile
(`"packages": {}`) — the frontend has **no npm dependencies**; do not add any.
`frontend/venv/` is an accidental second virtualenv; the canonical one is the
repo-root `venv/`. `data/` (referenced by model-path settings) does **not**
exist in the repo — custom weights must be supplied by the deployer.

---

## 3. Frontend Architecture

### Technology stack

- **Jinja2 templates** rendered by FastAPI (`backend/app.py`,
  `templates = Jinja2Templates(directory=.../frontend/templates)`).
- **Vanilla JavaScript** (two files, minified single-line style, no modules,
  no bundler, no framework).
- **Vanilla CSS** with CSS custom properties implementing a light/dark theme
  system.
- Static assets are served from `/assets/` (mounted to `frontend/static/` in
  `backend/app.py`). HTML references `/assets/css/style.css` and
  `/assets/js/*.js`. An HTTP middleware in `app.py` sets
  `Cache-Control: no-store` on `/assets/*` so JS changes are picked up
  immediately.

### Directory tree

```text
frontend/
├── templates/
│   ├── dashboard.html        # Main SPA-like console (live/history/analytics)
│   ├── login.html            # Sign-in form, posts to /auth/login
│   ├── register.html         # Registration form, posts to /auth/register
│   └── index.html            # LEGACY Phase-2 test page — NOT routed, unused
├── static/
│   ├── css/
│   │   └── style.css         # Entire design system (CSS vars, cards, tables)
│   └── js/
│       ├── auth.js           # Theme manager + Auth token/fetch wrapper
│       └── dashboard.js      # All dashboard behavior (IIFE, ~20 minified lines)
└── package-lock.json         # Empty stray file — ignore
```

### File responsibilities

| File | Responsibility |
|---|---|
| `templates/dashboard.html` | Single-page dashboard markup: sidebar nav (`live`, `history`, `analytics` views), stats cards, webcam `<img>` feed, upload form, history table + filters + pagination, analytics bar chart, event-detail modal. The `settings` view is **injected at runtime by JS**, not present in HTML. |
| `templates/login.html` | Auth card; inline `<script>` submits `application/x-www-form-urlencoded` to `POST /auth/login`, stores token via `Auth.setToken`, redirects to `/dashboard`. |
| `templates/register.html` | Auth card; inline `<script>` posts JSON to `POST /auth/register`, redirects to `/login`. New accounts get the `viewer` role. |
| `templates/index.html` | Early development page (webcam + upload test buttons). **No route renders it.** Keep or delete deliberately; do not wire new features to it. |
| `static/js/auth.js` | Two globals: `Theme` (auto-injects a `data-theme-toggle` button into `.user-menu`/`.auth-card`, persists choice in `localStorage` key `surveillance_theme`, syncs `color-scheme`) and `Auth` (token storage in `localStorage` key `surveillance_access_token`, `Auth.fetch()` wrapper that injects `Authorization: Bearer <token>` and force-redirects to `/login` on HTTP 401). |
| `static/js/dashboard.js` | One IIFE. Calls `Auth.requireAuth()` first; loads `/auth/me`, stats, sources, history, analytics; implements view switching, event review/delete, event modal, export CSV/PDF, webcam start/stop, media upload (with client-side AVIF→JPEG normalization via `createImageBitmap`+canvas). `installPhase10Ui()` dynamically creates the **Settings nav button + Settings view DOM** (alert cooldowns, Telegram toggles, camera admin). |
| `static/css/style.css` | Whole design system: `:root` CSS variables (`--primary:#1e3a8a`, `--accent:#06b6d4`, etc.), `[data-theme]` overrides, `.app-shell`/`sidebar`/`card`/`btn`/`badge-<type>`/`bar-*`/`modal` classes, responsive breakpoints at 900px and 620px. |

### Routing architecture

Server-rendered page routes (all `GET`, in `backend/app.py`):

| Route | Template | Auth |
|---|---|---|
| `/`, `/dashboard` | `dashboard.html` | Client-side guard only (`Auth.requireAuth()` redirects to `/login` if no token in localStorage). The HTML itself is served unauthenticated. |
| `/login` | `login.html` | Public |
| `/register` | `register.html` | Public |

There is no client-side router — "views" are `<section class="view">` elements
shown/hidden by `setView()` in `dashboard.js`.

### State management

None beyond a small `state` object inside `dashboard.js`
(`{user, page, pageSize, total}`) and `localStorage` for the JWT and theme.
There is no caching layer; every view switch re-fetches via `Auth.fetch()`.

### Authentication flow

1. `login.html` → `POST /auth/login` (OAuth2 form body) → `{access_token}` →
   `Auth.setToken()` → redirect to `/dashboard`.
2. `dashboard.js` → `Auth.requireAuth()` bounces to `/login` when no token.
3. Every API call goes through `Auth.fetch()`, which adds the bearer header and
   on `401` clears the token and redirects to `/login`.
4. `GET /auth/me` populates the topbar (`username`, `role`); role gates admin
   UI (delete buttons, settings save, camera admin panel).

### Styling / design system

- CSS variables only — see `design.md` for the intended palette (deep blue
  primary, cyan accent, slate surfaces). Dark mode is driven by
  `html[data-theme]` set by `Theme.apply()`; `prefers-color-scheme` is the
  default when nothing is stored.
- Threat-type badge classes: `.badge-weapon`, `.badge-accident`, `.badge-fire`,
  `.badge-smoke`, `.badge-violence`.

### Form handling / error handling

- Forms are plain `<form>` + `FormData`/`fetch` in inline template scripts
  (login/register) or `dashboard.js` handlers. Validation is HTML5 attributes
  (`required`, `minlength`) plus server-side Pydantic; errors render into
  `#formError` / `#settingsStatus` / `#uploadStatus` from `data.detail`.
- JS errors are funneled to `showError = e => console.error(e)`; most handlers
  end with `.catch(showError)`.

### Adding frontend functionality

- New dashboard panels: add a `<section class="view">` in `dashboard.html`,
  a nav `button[data-view="..."]`, a `titles[...]` entry, and handling inside
  `setView()` in `dashboard.js` (follow the `installPhase10Ui()` precedent for
  JS-injected UI).
- New API calls: always use `Auth.fetch()` — never raw `fetch()`. Only
  `/health` is intentionally public; `/upload`, `/video_feed`, `/stop_webcam`
  are authenticated since the remediation cycle (see section 8).

---

## 4. Backend Architecture

### Technology stack

- FastAPI 0.115, Uvicorn, Jinja2, python-multipart.
- OpenCV (`cv2`) for `VideoCapture`, JPEG encoding, annotation.
- Ultralytics YOLO + torch/torchvision for inference.
- SQLAlchemy 2.0 (declarative `Mapped`/`mapped_column` style), SQLite default.
- bcrypt + python-jose for auth; pydantic v2 schemas; email-validator.
- `requests` for Telegram HTTP calls; fpdf2 for PDF export.

### Directory tree

```text
backend/
├── __init__.py
├── app.py                     # FastAPI entrypoint: mounts, page routes,
│                              #   MJPEG endpoints, event-listener wiring
├── config.py                  # Centralized Settings (loads .env, defines dirs)
├── processing_loop.py         # Standalone headless runner (NOT used by app.py)
├── auth/
│   ├── __init__.py
│   ├── models.py              # UserModel, UserRole enum
│   ├── schemas.py             # Pydantic request/response models
│   ├── security.py            # bcrypt hashing + JWT encode/decode
│   ├── crud.py                # User DB operations + password-reset tokens
│   ├── dependencies.py        # get_current_user / require_admin / oauth2_scheme
│   └── routes.py              # /auth router
├── database/
│   ├── __init__.py
│   ├── database.py            # engine, SessionLocal, Base, get_db, init_db
│   ├── models.py              # EventModel (events table)
│   ├── crud.py                # Event queries: filters, counts, review, delete
│   ├── routes.py              # /api/events router (history, review, export,
│   │                          #   analytics, maintenance)
│   ├── db_listener.py         # EventManager listener → create_event
│   ├── export.py              # generate_csv / generate_pdf (fpdf2)
│   ├── retention.py           # cleanup_old_events, find_orphaned_screenshots
│   ├── camera_model.py        # CameraModel (cameras table)
│   ├── camera_crud.py         # Camera DB operations
│   ├── camera_routes.py       # /api/cameras router (+ MJPEG feed)
│   ├── system_settings_model.py   # SystemSettingsModel (single-row JSON store)
│   ├── system_settings_crud.py    # get/update settings, per-type lookups
│   └── settings_routes.py     # /api/settings router
├── detection/
│   ├── __init__.py
│   ├── base_detector.py       # Detection dataclass + BaseDetector interface
│   ├── detector_manager.py    # DetectorManager: runs all detectors, resolves
│   │                          #   weapon-vs-accident conflicts, draws boxes
│   ├── fire_smoke_detector.py # YOLO; inert until models/fire_smoke.pt exists
│   ├── weapon_detector.py     # YOLO multi-crop scan; inert without weights
│   ├── violence_detector.py   # Temporal stub (16-frame buffer); always []
│   └── accident_detector.py   # YOLO custom weights OR vehicle-tracking
│                              #   heuristic fallback
├── events/
│   ├── __init__.py
│   ├── event.py               # SecurityEvent dataclass
│   ├── debouncer.py           # Per-(source,event_type) thread-safe cooldown
│   └── event_manager.py       # Detection→debounce→screenshot→listeners
├── telegram_bot/
│   ├── __init__.py
│   └── alert_sender.py        # Synchronous Telegram alerts via requests
├── utils/
│   ├── __init__.py
│   ├── video_stream.py        # VideoStream, WebcamManager,
│   │                          #   CameraStreamManager, resolve_source
│   ├── upload_handler.py      # Upload validation + UUID save + listing
│   └── screenshot.py          # save_screenshot() → static/screenshots/
└── models/
    └── .gitkeep               # Reserved for custom weights (fire_smoke.pt,
                               #   violence.pt); *.pt is gitignored
```

### Module responsibilities

#### `app.py` — composition root

- Creates the `FastAPI` app; `/assets` → `frontend/static/` remains the
  only static mount. Evidence media moved behind the authenticated
  `/api/media/{folder}/{file}` route (see section 8).
- Middleware: `disable_asset_cache` adds `Cache-Control: no-store` on `/assets`.
- Lazily singleton-loads `DetectorManager` via `get_detector_manager()` +
  `threading.Lock` — the expensive YOLO models load on the **first stream
  request**, not at startup.
- Creates one module-level `EventManager` (`_event_manager`) and registers
  three listeners in order: `log_security_event` (console), `save_event_to_db`
  (DB persistence), `send_telegram_alert` (Telegram).
- `@app.on_event("startup")` → `init_db()` (create-all).
- Includes routers: `events_router`, `auth_router`, `settings_router`,
  `cameras_router`.
- `processed_mjpeg_frames(stream, source, target_fps)` is the shared
  generator: `stream.read()` → on `should_process` frames runs
  `detector_manager.detect_all()` → `_event_manager.process_detections()` →
  `draw_all()` annotation → JPEG-encode → yield MJPEG chunk → `time.sleep`
  throttle.
- Owns these endpoints directly: `/`, `/login`, `/register`, `/dashboard`,
  `/health`, `/config-check`, `/video_feed`, `/stop_webcam`, `/upload`,
  `/uploads`, `/video_feed/uploaded/{filename}`.
- `/video_feed/uploaded/{filename}` guards against path traversal
  (`is_relative_to(UPLOADS_DIR)`), serves images as single annotated JPEGs
  (with an AVIF passthrough for Safari uploads OpenCV can't decode), and
  streams videos as MJPEG throttled to 25 fps.
- `if __name__ == "__main__"` runs uvicorn from `settings` with
  `reload=settings.DEBUG`.

#### `config.py` — settings

- `BASE_DIR` = repo root; `load_dotenv(BASE_DIR / ".env")`.
- `Settings` class attributes populated via `os.getenv` with defaults:
  JWT (`JWT_SECRET_KEY`, `ACCESS_TOKEN_EXPIRE_MINUTES`,
  `PASSWORD_RESET_TOKEN_EXPIRE_MINUTES`), Telegram (`TELEGRAM_BOT_TOKEN`,
  `TELEGRAM_CHAT_ID`), `DATABASE_URL`, detection thresholds
  (`CONFIDENCE_THRESHOLD` 0.6, `WEAPON_CONFIDENCE_THRESHOLD` 0.0015,
  `ACCIDENT_CONFIDENCE_THRESHOLD` 0.5), `FRAME_SKIP` 5,
  `ALERT_COOLDOWN_SECONDS` 45, `ACCIDENT_MODEL_PATH` /
  `WEAPON_MODEL_PATH` (default `data/<X>_detect/best.pt`), `APP_HOST`,
  `APP_PORT`, `DEBUG`, path constants (`MODELS_DIR`, `SCREENSHOTS_DIR`,
  `UPLOADS_DIR`), and `THREAT_TYPES = [fire, smoke, weapon, violence, accident]`.
- Side effect at import: `mkdir` for screenshots, uploads, models dirs.
- **Convention:** all modules import `settings` from here; nothing else reads
  `os.environ`.

#### `processing_loop.py` — headless runner (orphaned)

`run_surveillance(source, source_label)` wires `DetectorManager` +
`EventManager` + `VideoStream` without HTTP. **Nothing imports it.** It is a
kept utility/entry point for CLI use; note its `EventManager` has only a
console listener (no DB/Telegram).

#### `auth/` — authentication & users

- `models.py`: `UserRole` enum (`ADMIN`/`VIEWER`); `UserModel` — `users`
  table: `id`, `username` (unique), `email` (unique), `hashed_password`,
  `role` (SQLAlchemy `Enum`), `is_active`, `created_at`, `reset_token`,
  `reset_token_expires`; `to_dict()` returns the safe public shape.
- `security.py`: `hash_password`/`verify_password` (bcrypt, truncates to 72
  bytes), `create_access_token`/`decode_access_token` (HS256 JWT with `exp`).
- `crud.py`: user lookups, `create_user` (raises `ValueError` on duplicates),
  `authenticate_user`, `set_user_role`, `deactivate_user` (soft delete),
  password-reset token create/consume (one-time, `secrets.token_urlsafe(32)`,
  expiry from settings).
- `dependencies.py`: `oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")`;
  `get_current_user` decodes JWT `sub` → user lookup → rejects
  inactive/invalid with 401; `require_admin` wraps it and 403s non-admins.
- `schemas.py`: `UserRegister` (username 3–50, `EmailStr`, password 8–72),
  `UserResponse`, `Token`, `PasswordResetRequest`, `PasswordResetConfirm`,
  `RoleUpdateRequest`.
- `routes.py` (`/auth` prefix):
  - `POST /register` → 201 + `UserResponse` (always `viewer`).
  - `POST /login` (OAuth2PasswordRequestForm) → `{access_token, token_type}`.
  - `GET /me` → current user (auth required).
  - `POST /password-reset/request` → creates token and **logs it at INFO**
    (dev-only; no email provider exists).
  - `POST /password-reset/confirm` → one-time token reset.
  - `PATCH /users/{user_id}/role`, `DELETE /users/{user_id}` → admin only.

#### `database/` — persistence layer

- `database.py`: `engine` from `settings.DATABASE_URL`
  (`check_same_thread=False` auto-added for SQLite), `SessionLocal`,
  `Base(DeclarativeBase)`, `get_db()` request-scoped generator dependency,
  `init_db()` importing all model modules then `Base.metadata.create_all` —
  **create-only, no migrations**; schema changes need manual handling.
- `models.py`: `EventModel` — `events` table: `id`, `event_type`, `label`,
  `confidence`, `timestamp`, `source`, `screenshot_path`, `reviewed`,
  `is_false_positive`, `created_at`; composite index
  `ix_events_type_timestamp`; `to_dict()` for API payloads.
- `camera_model.py`: `CameraModel` — `cameras`: `id`, `name`, `source`,
  `active`, `created_at`.
- `system_settings_model.py`: `SystemSettingsModel` — single-row (`id=1`)
  `system_settings` table with JSON columns `cooldown_by_type` and
  `notify_by_type`, seeded from `settings.THREAT_TYPES` +
  `ALERT_COOLDOWN_SECONDS`.
- `crud.py` / `camera_crud.py` / `system_settings_crud.py`: plain functions
  taking `db: Session`; `get_events`/`count_events` share the same optional
  filter set (type, date range, confidence range, reviewed, source) +
  offset/limit; `system_settings_crud` exposes `get_cooldown_for_type` and
  `is_notification_enabled` used by the event and Telegram layers.
- `routes.py` (`/api/events` prefix — all require `get_current_user` unless
  noted):
  - `GET /` — filtered paginated list (`skip`/`limit`, default 50, max 200).
  - `GET /sources` — distinct event sources for filter dropdowns.
  - `GET /analytics/by-type` — `{"type": count}` with optional `start_date`.
  - `GET /export?format=csv|pdf` — downloads an incident report (max 5000 rows).
  - `GET /{event_id}` — single event; `_event_response` adds `screenshot_url`
    (`/media/screenshots/<name>`).
  - `PATCH /{event_id}/review?is_false_positive=` — mark reviewed.
  - `DELETE /{event_id}` — **admin only**.
  - `POST /maintenance/cleanup?retention_days&dry_run` — **admin only**;
    defaults to `dry_run=True`.
  - `GET /maintenance/orphaned-screenshots` — **admin only**.
- `camera_routes.py` (`/api/cameras`): `GET /` list (auth), `POST /` create
  (admin), `PATCH /{id}/active?active=` toggle + stream release (admin),
  `DELETE /{id}` (admin), `GET /{id}/feed` MJPEG via `CameraStreamManager`
  (auth; 409 when inactive).
- `settings_routes.py` (`/api/settings`): `GET /` (auth), `PATCH /` (admin)
  with `_validate()` — keys must be in `THREAT_TYPES`, cooldowns 0–86400.
- `db_listener.py`: `save_event_to_db(event)` — listener that opens its own
  `SessionLocal` per event (listeners run inside the streaming thread).
- `export.py`: `generate_csv` (UTF-8) and `generate_pdf` (landscape A4 table
  via fpdf2).
- `retention.py`: `cleanup_old_events(db, retention_days, dry_run)` deletes
  old events + their screenshot files; `find_orphaned_screenshots(db)` diffs
  disk vs. DB references; `_screenshot_file` path-traversal-guards deletes.

#### `detection/` — pluggable threat detectors

- `base_detector.py`: `@dataclass Detection(event_type, confidence, bbox,
  label)` and `BaseDetector` with `detect(frame) -> list[Detection]` and a
  shared `draw_detections()` (colored per-type boxes, 3-decimal confidence).
- `detector_manager.py`: instantiates all four detectors once;
  `detect_all(frame)` merges results — fire/smoke + violence pass through
  unconditionally, then **weapon-vs-accident arbitration**: a strong weapon
  hit (≥0.05) wins; a broad accident box (≥25% of frame area, conf ≥0.55)
  wins; otherwise overlapping (IoU > 0.1) accident boxes are suppressed in
  favor of weapon boxes. `draw_all` delegates to the fire/smoke draw helper.
- `fire_smoke_detector.py`: loads `backend/models/fire_smoke.pt` if present,
  else `yolo11n.pt` and returns `[]` (disabled fallback).
- `weapon_detector.py`: loads `settings.WEAPON_MODEL_PATH`
  (`data/Weapon_detect/best.pt`), else `yolo11n.pt` and returns `[]`.
  Runs the model on three overlapping horizontal crops (66% width at
  left/center/right offsets) so small edge weapons keep enough pixels;
  filters by class name, size/aspect heuristics, edge-pillar rejection,
  and IoU-dedupes candidates.
- `violence_detector.py`: keeps a 16-frame 112×112 deque; **model loading and
  inference are stubbed** (`_load_model` sets a flag, `confidence = 0.0`) —
  always returns `[]`. The pipeline around it is real; only the model is TODO.
- `accident_detector.py`: if `settings.ACCIDENT_MODEL_PATH`
  (`data/Accident_detect/best.pt`) exists, emits boxes whose label is
  accident/crash/collision above `ACCIDENT_CONFIDENCE_THRESHOLD`. Otherwise a
  **heuristic fallback** runs `model.track` on vehicle classes: sudden-stop
  (velocity drop below 30% of a >25 px/frame previous velocity) and
  collision-overlap (two tracked vehicles with IoU > 0.3) heuristics.

#### `events/` — event pipeline

- `event.py`: `SecurityEvent` dataclass (`event_type`, `confidence`,
  `timestamp`, `source`, `screenshot_path`, `label`, `bbox`) + `to_dict()`.
- `debouncer.py`: thread-safe `(source, event_type) → last_fired` map;
  `should_fire()` enforces a per-call cooldown override;
  `reset(source=...)` is called by `/stop_webcam`.
- `event_manager.py`: `process_detections(frame, detections, source)` — for
  each detection, consult the debouncer with a **DB-backed per-type cooldown
  lookup** (`get_cooldown_for_type`, falling back to
  `ALERT_COOLDOWN_SECONDS`), annotate the frame, `save_screenshot`, build a
  `SecurityEvent`, and notify each listener inside try/except so one failing
  listener can't break the others or the stream.

#### `telegram_bot/` — alerts

- `alert_sender.py`: **non-blocking** `send_telegram_alert(event)` listener —
  writes a `notification_ledger` row and enqueues; a daemon worker delivers
  with retries (see section 8). Pre-remediation it was synchronous —
  checks the per-type `notify_by_type` DB flag, then `TELEGRAM_BOT_TOKEN` /
  `TELEGRAM_CHAT_ID` configuration (treating the `.env.example` placeholder
  strings as unconfigured), sends `sendPhoto` with the event screenshot or
  falls back to `sendMessage`; up to 2 attempts with a 2 s delay and 10 s
  timeout; never raises. `send_test_message()` is the manual credential check.
- **Note:** `python-telegram-bot` is pinned in `requirements.txt` but **not
  imported anywhere** — delivery is raw `requests` to `api.telegram.org`.

#### `utils/` — shared helpers

- `video_stream.py`:
  - `VideoStream` wraps `cv2.VideoCapture` (int index or file path), is
    lock-guarded, yields `(success, frame, should_process)` where
    `should_process` is true every `FRAME_SKIP`-th frame; `mjpeg_frames()`
    yields MJPEG chunks with optional `target_fps` throttle; `release()`.
  - `MonitoredSource` — broadcast worker owning one capture thread per
    source; detection runs once per frame for all viewers and with zero
    viewers (see section 8).
  - `WebcamManager`/`CameraStreamManager` — now manage `MonitoredSource`
    workers per source/camera instead of per-viewer capture reads.
  - `resolve_source(str)` — digit strings become int webcam indexes.
- `upload_handler.py`: extension whitelist PLUS content validation
  (magic-byte checks per format; malformed/polyglot/empty rejected; orphans
  removed; 10/min per-IP rate limit). 500 MB cap enforced while streaming 1 MB
  chunks to `static/uploads/<uuid4><ext>`; `list_uploaded_files()`;
  `save_uploaded_video`/`list_uploaded_videos` backward-compat aliases.
- `screenshot.py`: `save_screenshot(frame, event_type)` →
  `static/screenshots/<type>_<yyyymmdd_hhmmss>_<uuid8>.jpg`.

### API surface summary

| Prefix | File | Auth |
|---|---|---|
| `/auth/*` | `backend/auth/routes.py` | Mixed: register/login/reset public; me/users protected |
| `/api/events/*` | `backend/database/routes.py` | All authenticated; delete + maintenance admin-only |
| `/api/cameras/*` | `backend/database/camera_routes.py` | Authenticated; mutations admin-only |
| `/api/settings/*` | `backend/database/settings_routes.py` | GET authenticated; PATCH admin-only |
| `/`, `/login`, `/register`, `/dashboard`, `/health`, `/assets/*` | `backend/app.py` | Public |
| `/config-check`, `/video_feed*`, `/stop_webcam`, `/upload*`, `/api/media/*`, `/api/detectors` | `backend/app.py` | Authenticated (`/config-check`, `/api/detectors` admin) |

### Request/response & error conventions

- Route signatures declare `db: Session = Depends(get_db)` and an unused
  `_user`/`_admin` dependency parameter purely for enforcement.
- Validation lives in Pydantic models (`auth/schemas.py`) or inline route
  `Query(...)` constraints (`ge`/`le`, `pattern`); a few routers define small
  local `BaseModel`s (`CameraCreate`, `SettingsUpdate`).
- Errors are `HTTPException` with a `detail` string; domain errors inside CRUD
  raise `ValueError` which routes translate to 400. Detection failures inside
  the MJPEG loop are caught and printed so the stream never dies.
- ORM objects expose `to_dict()`; routes build response dicts manually (there
  are no response-model DTOs outside `auth/schemas.py`).

### Middleware & lifecycle

- Single middleware: `disable_asset_cache` (no-store on `/assets/*`).
- `on_event("startup")` → `init_db()`. No shutdown event; `WebcamManager` and
  `CameraStreamManager` refcount streams per-client.
- No CORS middleware (frontend is same-origin), no rate limiting, no HTTPS
  enforcement — production hardening is an open item.

### Background jobs / scheduled tasks

- `MonitoredSource` daemon threads: one per active camera + webcam;
  detection + MJPEG encode happen there, not per request (see section 8).
- `telegram-alert-sender` daemon thread drains the alert queue.
- Retention cleanup is a manually-invoked admin endpoint.

### Logging & monitoring

- `logging.basicConfig(level=logging.INFO)` in `app.py`; module loggers
  (`logger = logging.getLogger(__name__)`) in `auth/routes.py`,
  `db_listener.py`, `retention.py`, `alert_sender.py`. Older code uses
  `print()` (`[DetectorManager]`, `[EVENT]`, detection-loop failures).
- Monitoring hooks: `/health` (dashboard polls it) and `/config-check`
  (reports settings + whether Telegram is configured, without leaking values).

---

## 5. Frontend ↔ Backend Communication

Everything is same-origin HTTP; there are no websockets and no CORS layer.

| Flow | Frontend | Backend |
|---|---|---|
| Page load | Browser `GET /`, `/login`, `/register` | `templates.TemplateResponse` in `backend/app.py` |
| Login | `login.html` inline script → `POST /auth/login` as `application/x-www-form-urlencoded` | `auth/routes.py::login` → JWT |
| Register | `register.html` inline script → `POST /auth/register` JSON | `auth/routes.py::register` |
| Authenticated API | `Auth.fetch(url, opts)` in `auth.js` adds `Authorization: Bearer <jwt>`; 401 → clear token + redirect `/login` | `get_current_user`/`require_admin` in `auth/dependencies.py` |
| Live webcam | `dashboard.js` sets `<img src="/video_feed?t=...&access_token=<jwt>">` | MJPEG `StreamingResponse` — `WebcamManager` `MonitoredSource` subscriber |
| Stop webcam | `POST /stop_webcam` (`Auth.fetch`) | `WebcamManager.release()` + debouncer reset |
| Upload media | `dashboard.js` → `POST /upload` `multipart/form-data` (images pre-normalized to JPEG in-browser) | `upload_handler.save_uploaded_file` → `{filename, stream_url}` |
| View uploaded | `<img>`/`<video>` `src` = `/video_feed/uploaded/<file>?access_token=<jwt>` (annotated stream) or `/api/media/uploads/<file>` (raw playback) | `app.py::video_feed_uploaded` / authenticated media route |
| Event history | `GET /api/events/?<filters>` (paged) | `database/routes.py::list_events` |
| Event detail/review/delete | `GET`/`PATCH /api/events/{id}(/review)`, `DELETE` (admin) | `database/routes.py` |
| Analytics | `GET /api/events/analytics/by-type` | `crud.get_event_counts_by_type` |
| Export | `GET /api/events/export?format=csv|pdf` → blob download | `export.py` |
| Settings | `GET`/`PATCH /api/settings/` | `settings_routes.py` |
| Cameras | `GET`/`POST`/`PATCH`/`DELETE /api/cameras/*` | `camera_routes.py`; `GET /{id}/feed` returns MJPEG but requires a bearer token (see caveat below) |
| Screenshots | `<img src="/api/media/screenshots/<file>?access_token=<jwt>">` | authenticated media route |
| Health | `fetch('/health')` | `app.py::health_check` |

**Format conventions:** JSON bodies for API calls; `detail` is the error
field clients read. MJPEG streams use `multipart/x-mixed-replace;
boundary=frame` consumed by plain `<img>` tags.

**Caveat:** `GET /api/cameras/{id}/feed` requires a bearer token, but the
dashboard never creates a camera-feed `<img>` today, so the header problem
for `<img>` requests is currently latent. If you add camera feeds to the UI,
fetch-and-blob or token-in-query plumbing will be needed.

### End-to-end detection flow (the core pipeline)

```text
MonitoredSource worker thread              (utils/video_stream.py)
  └─ VideoStream.read() — one capture per source, broadcast to viewers
  └─ every FRAME_SKIP-th frame → shared DetectorManager.detect_all(frame)
       (detection/*_detector.py, arbitration in detector_manager.py;
        singleton in detection/shared.py)
  └─ detections → EventManager.process_detections(frame, dets, source)
       (events/event_manager.py; singleton in events/shared.py)
       ├─ Debouncer.should_fire(source, type, cooldown_from_DB_cached)
       ├─ save_screenshot(annotated_frame) → static/screenshots/
       ├─ SecurityEvent built (event_id set after persistence)
       └─ listeners:
            ├─ log_security_event      (console print)
            ├─ save_event_to_db        → events table (severity/status)
            └─ send_telegram_alert     → notification_ledger row +
                                         enqueue → telegram-alert-sender
                                         worker delivers w/ retries
```

---

## 6. Development Conventions (as actually used)

- **Module layout:** `backend/<domain>/<layer>.py` — `*_model.py`
  (SQLAlchemy), `*_crud.py` (queries), `*_routes.py` (APIRouter), plus
  `schemas.py`/`security.py`/`dependencies.py` in `auth/`. Follow this split
  when adding features.
- **Naming:** `snake_case` functions/files; `PascalCase` classes; `*Model`
  suffix for ORM classes; `*Manager` for orchestrators (`DetectorManager`,
  `EventManager`, `WebcamManager`, `CameraStreamManager`); routers use
  `prefix="/api/<resource>"` except `/auth`.
- **Type hints:** modern `X | None` / `list[...]` syntax (Python 3.11),
  `Mapped`/`mapped_column` ORM style. Docstrings on nearly every public
  function — keep writing them.
- **Configuration:** only `backend/config.py` touches `os.environ`; every
  other module does `from backend.config import settings`.
- **Data objects:** `@dataclass` for `Detection` and `SecurityEvent`; ORM rows
  expose `to_dict()` for serialization.
- **Event pattern:** listener/observer on `EventManager` — new sinks
  (webhooks, email) should register as listeners in `app.py`, not be called
  from detectors. Detectors only return `Detection` objects.
- **Resilience:** detection errors are caught inside the MJPEG loop; event
  listeners are individually try/excepted; Telegram never raises.
- **Threading:** `threading.Lock` guards shared captures and the lazy detector
  singleton; `Debouncer` is lock-guarded; DB listeners open their own
  `SessionLocal` per call (request-scoped `get_db` is for routes only).
- **HTTP responses:** `StreamingResponse` for MJPEG/exports; static files via
  mounts, not route reads.
- **Imports:** absolute `from backend.x.y import z` everywhere (app is run as
  `backend.app` from the repo root).
- **Frontend:** minified-ish single-line vanilla JS; `Auth.fetch` for
  authenticated calls; `data-detail` error surfacing; `data-view` view
  switching; CSS variables for theming.

### Caution — `Rules.md` vs. code drift

`Rules.md` describes *intended* standards that the code partially violates:
it prescribes `python-telegram-bot`'s async API (code uses sync `requests`),
forbids `localStorage` (auth.js uses it for token/theme), and prescribes
YOLO26 stock weights (code loads `yolo11n.pt`). When extending code, match
the **existing code patterns**; treat `Rules.md` as advisory unless the user
says otherwise.

---

## 7. Database & Configuration

### Engine & models

- `DATABASE_URL` default `sqlite:///./surveillance.db`; engine created in
  `backend/database/database.py` with `check_same_thread=False` for SQLite.
- **No Alembic / no migration tooling.** Schema = `Base.metadata.create_all`
  in `init_db()` at startup — it creates missing tables but never alters
  existing ones. Changing a model on an existing DB requires a manual
  migration or deleting `surveillance.db`.

Tables (verified against `surveillance.db`):

- `users` — `id`, `username`, `email`, `hashed_password`, `role`
  (`admin`/`viewer`), `is_active`, `created_at`, `reset_token`,
  `reset_token_expires` (`backend/auth/models.py`).
- `events` — `id`, `event_type`, `label`, `confidence`, `timestamp`,
  `source`, `screenshot_path`, `reviewed`, `is_false_positive`, `created_at`;
  index `ix_events_type_timestamp` (`backend/database/models.py`).
- `cameras` — `id`, `name`, `source`, `active`, `created_at`
  (`backend/database/camera_model.py`).
- `system_settings` — single row `id=1`, JSON `cooldown_by_type`,
  JSON `notify_by_type`, `updated_at`
  (`backend/database/system_settings_model.py`).

There are **no FK relationships** between tables; `events.source` is a free
string (e.g. `"webcam"`, an upload filename) and settings are JSON blobs.

### Environment variables (`.env`, see `.env.example`)

| Variable | Purpose |
|---|---|
| `JWT_SECRET_KEY` | HS256 signing key — **required**; startup aborts on missing/placeholder/short (<32) |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | JWT lifetime (default 1440) |
| `PASSWORD_RESET_TOKEN_EXPIRE_MINUTES` | Reset-token lifetime (30) |
| `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | Telegram delivery; placeholder strings count as "unconfigured" |
| `DATABASE_URL` | SQLAlchemy URL |
| `CONFIDENCE_THRESHOLD` | Generic detector cutoff (0.6) |
| `WEAPON_CONFIDENCE_THRESHOLD` | Weapon-only cutoff (0.0015 — model emits very low scores) |
| `ACCIDENT_CONFIDENCE_THRESHOLD` | Accident cutoff (0.5) |
| `ACCIDENT_MODEL_PATH` / `WEAPON_MODEL_PATH` | Custom weights locations (defaults under `data/` which is gitignored) |
| `FRAME_SKIP` | Process every Nth frame (5) |
| `ALERT_COOLDOWN_SECONDS` | Default per-(source,type) debounce (45); overridable per-type in `system_settings` |
| `APP_HOST` / `APP_PORT` / `DEBUG` | Bind address / port / uvicorn reload |

Secrets live only in `.env` (gitignored). `config.py` exposes values via
`settings`; `/config-check` reveals *whether* Telegram is configured, never
the values.

### Model weights inventory

| Weights | Path | Status |
|---|---|---|
| Stock YOLO | `yolo11n.pt` (root) | Present, committed — fallback for fire/smoke, weapon, accident |
| Fire/smoke | `backend/models/fire_smoke.pt` | **Absent** → detector disabled |
| Weapon | `data/Weapon_detect/best.pt` | **Absent** → detector disabled |
| Violence | `backend/models/violence.pt` | **Absent** → detector stub returns `[]` |
| Accident | `data/Accident_detect/best.pt` | **Absent** → vehicle-tracking heuristic fallback active |

### Third-party integrations

- **Telegram Bot API** — `api.telegram.org/bot<token>/sendPhoto|sendMessage`.
- **Ultralytics YOLO** — may auto-download stock weights on first run.
- No email/SMTP provider (password reset only logs the token), no cloud
  storage, no message queue, no external database.

### Dev vs. production

- Dev: SQLite, `DEBUG=True` (uvicorn reload), password-reset tokens logged,
  `JWT_SECRET_KEY` dev default.
- Production expectations (from docs, not implemented): PostgreSQL via
  `DATABASE_URL`, real SMTP for resets, real Telegram credentials,
  `DEBUG=False`, strong `JWT_SECRET_KEY`.

---

## 8. Known gaps & traps for agents

1. `frontend/templates/index.html` is unrouted legacy — don't extend it.
2. `backend/processing_loop.py` is standalone; editing it does not affect the
   web app.
3. `python-telegram-bot` is installed but unused; alerts use `requests`.
4. Violence detection is a stub — the temporal buffer exists, inference TODO.
5. Fire/smoke and weapon detectors silently return `[]` without their custom
   weights (`data/` is absent); the same for accident's custom model (it has
   a heuristic fallback).
6. `GET /api/cameras/{id}/feed` requires auth but `<img>` tags can't send
   headers — an open design gap before adding camera feeds to the UI.
7. `init_db` never alters tables — model changes on an existing DB need a
   manual migration strategy.
8. `@app.on_event("startup")` is deprecated in FastAPI — works today, but a
   `lifespan` handler is the modern replacement if you touch it.
9. `detections` handling: `ViolenceDetector` emits `bbox=None` events —
   `draw_detections` skips them but screenshots/alerts still work.
10. `dashboard.js`/`style.css`/`dashboard.html` are near-minified single-line
    files — edits require care with quoting/formatting; `?v=N` cache-busting
    query on the `dashboard.js` script tag may need bumping (middleware
    already sets no-store on `/assets`).

---

## 9. Instructions for AI Coding Agents

1. **Always read `bot.md` before making any project modifications**, alongside
   `Rules.md`, `Architecture.md`, and `memory.md` for intent vs. reality.
2. Understand the existing pipeline (stream → detect → debounce → screenshot
   → listeners) before implementing anything that touches detection or events.
3. Follow the existing `model/crud/routes` layering and `*Manager`
   orchestration patterns; don't restructure or rename existing files.
4. Do not duplicate existing components, utilities, services, or business
   logic — check `utils/`, `crud` modules, and `Auth`/`Theme` in `auth.js`
   first; reuse them.
5. Do not introduce new libraries without a valid technical reason — the
   frontend intentionally has zero dependencies and no build step.
6. Never modify unrelated functionality while implementing a requested
   feature.
7. Keep frontend/backend contracts stable: JSON `{detail}` errors, `to_dict()`
   response shapes, `/api/*` prefixes, `Auth.fetch` for authenticated calls.
8. Schema changes: `init_db()` only creates tables. Coordinate manual
   migration steps with the user; don't silently alter `surveillance.db`.
9. Never hardcode credentials or sensitive configuration — add env vars to
   `backend/config.py` + `.env.example` (with placeholder values only).
10. Preserve the CSS-variable design system (`design.md` palette,
    `.badge-<type>` classes, light/dark theming) and the existing
    minified-JS style when editing frontend files.
11. Detectors must return `list[Detection]` only — persistence, screenshots,
    and notifications belong to the `EventManager` listener chain, not the
    detectors.
12. Verify changes with what's available: `python -m uvicorn backend.app:app`
    smoke test, `/health`, `/config-check`, `/docs`, and exercising the
    relevant endpoints — there is no test suite to lean on.
13. Keep `memory.md`'s session log and this file accurate: **update `bot.md`
    whenever a significant architectural or structural change is introduced.**

---

*Generated from a full source-code read of the repository. Last verified:
2026-12-10.*

---

## 8. Post-Remediation Architecture (second session, 2026-12)

Sections 1–7 above describe the pre-remediation tree. The remediation
cycle (see `SENTINEL_X_REMEDIATION_TRACKER.md`,
`SENTINEL_X_POST_REMEDIATION_REPORT.md`) changed the following — treat
this section as authoritative where they disagree:

### Authentication & configuration
- `backend/config.py::_load_jwt_secret` runs at import: the app **refuses
  to boot** if `JWT_SECRET_KEY` is missing, a known placeholder, or
  <32 chars. `.env` holds a rotated 64-char secret (gitignored).
- `backend/auth/security.py` issues `exp`+`iat`+`iss` (`TOKEN_ISSUER =
  "sentinel-x"`) and `decode_access_token` requires all three claims plus
  the issuer. Pre-rotation tokens (including forged ones) are dead.
- `/docs`, `/redoc`, `/openapi.json` exist only when `DEBUG` is true;
  `/config-check` is admin-only; `/health` stays public.

### Media & evidence access control
- The public `/static` and `/media` mounts are **gone**. Evidence is
  served by the authenticated route `/api/media/{uploads|screenshots}/
  {filename}` (404 on missing/traversal).
- `backend/auth/dependencies.py::get_current_user_media` accepts a Bearer
  header **or** `?access_token=<jwt>` so `<img>`/`<video>` tags can
  authenticate; `frontend/static/js/dashboard.js` appends the stored
  token to every media/stream URL. **Known residual (R-1):** the JWT
  lands in uvicorn access logs / browser history / proxy logs — a
  short-lived media token or HttpOnly cookie is the planned follow-up.
- Auth now covers `/uploads`, `/upload`, `/video_feed`, `/stop_webcam`,
  `/api/cameras/*`, `/api/events/*` — anonymous gets 401 everywhere.

### Upload validation
- `backend/utils/upload_handler.py` validates **content, not
  extension**: magic-byte checks per image/video format, size cap,
  safe server-side names, malformed/polyglot/empty → 400, rejected
  files removed (no orphans), 10 uploads/min per client-IP → 429.

### CCTV detection — MonitoredSource
- `backend/utils/video_stream.py::MonitoredSource` is a broadcast
  worker: one daemon thread owns the `cv2.VideoCapture`, runs detection
  once per processed frame (frame-skip honoured), and fans one encoded
  MJPEG out to all subscribers via a condition variable. Detection
  runs **with zero viewers**. Reconnect backoff is built in; `stop()`
  sets `_stop` (no `join()` — known nit R-2).
- `backend/detection/shared.py` + `backend/events/shared.py` hold the
  lazily-created process-wide `DetectorManager` / `EventManager`
  singletons shared by webcam, uploads and camera workers (avoids
  circular imports). `detector_status()` reports per-detector
  `available`/`mode`/`weights_present` truthfully — disabled detectors
  never load stock YOLO.
- `backend/app.py` `/video_feed` subscribes to the shared webcam
  `MonitoredSource`; `/api/cameras/{id}/feed` does the same via
  `CameraStreamManager`; startup launches workers for every `active`
  camera row; shutdown calls `stop_all()`. **Latent risk (R-4):**
  shared `DetectorManager` is called from multiple worker threads with
  no lock — fine while only the accident heuristic runs.
- Admin endpoint `GET /api/detectors` exposes the status map.

### Event pipeline & incident lifecycle
- `SecurityEvent` gained `event_id` — set by `db_listener` after
  persistence so later listeners can reference the incident.
- `events` table gained `severity`, `status`, `acknowledged_at`,
  `resolved_at` via additive `ALTER TABLE` in
  `database.py::_migrate_events_table` (+ `ix_events_status` index).
  Severity is a deterministic type+confidence map
  (`crud.severity_for`). Statuses: `new` → `acknowledged` → `resolved`
  via idempotent `PATCH /api/events/{id}/acknowledge|resolve`; list
  filters `status`/`severity` accepted. Dashboard shows severity +
  Ack/Resolve buttons.
- `Debouncer` evicts entries older than the max-seen-cooldown horizon
  once the map exceeds 512 keys (bounded memory).

### Notification ledger & background delivery
- `notification_ledger` table (`NotificationModel`): `pending` →
  `sent`/`failed`/`skipped`, `attempts`, `last_error`, `sent_at`,
  `acknowledged_at` (stamped when the incident is acknowledged).
- `alert_sender.py` is **non-blocking**: `send_telegram_alert` (still the
  event listener) dedups per `event_id`, writes a `pending` row and
  enqueues its id; a daemon `_send_worker` performs up to 3 attempts
  with backoff and records the outcome. `GET /api/events/{id}/
  notifications` returns the ledger. **Known gap (R-3):** no startup
  sweep — `pending` rows orphaned by a crash are never retried.
- `system_settings_crud` TTL-caches (15 s) `cooldown_by_type` /
  `notify_by_type`; `update_settings` invalidates. `EventManager`
  fetches the cooldown map once per frame-batch.

### Database
- SQLite connections get `journal_mode=WAL`, `busy_timeout=15000`,
  `synchronous=NORMAL`; `connect_args` timeout 15 s. New tables:
  `notification_ledger`. Existing DBs are migrated additively —
  never destructively.

### Tests
- `tests/test_critical_workflows.py` — 28 stdlib-`unittest` cases on an
  isolated temp DB (`TestClient`, httpx already a dep; pytest can
  collect). Covers token forgery/expiry, media auth, upload content
  validation, lifecycle transitions, mocked notification delivery,
  debouncer bounds, detector-endpoint auth. Run:
  `venv/Scripts/python.exe -m unittest discover -s tests -v`
