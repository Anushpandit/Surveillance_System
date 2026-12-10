# SENTINEL-X — Complete Viva Knowledge Base

Master study document. Covers every area; the sibling docs
(`SENTINEL_X_FILE_BY_FILE_GUIDE.md`, `SENTINEL_X_API_REFERENCE.md`,
`SENTINEL_X_VIVA_QUESTION_BANK.md`, `SENTINEL_X_IMPLEMENTATION_STATUS.md`,
`SENTINEL_X_DEMO_FLOW.md`) go deeper on specific parts.

---
## PART 1 — Overview

**What it is:** a web intelligent-surveillance platform — captures video from webcams, IP cameras/files and uploads, runs computer-vision threat detection, creates incidents with evidence, and fires Telegram alerts to responders.

**Problem solved:** traditional CCTV requires a human watching screens — fatigue, missed events, slow reaction, and no auditable "saw → alerted → resolved" trail.

**Users:** monitoring operators (viewer), administrators (admin), emergency responders (receive alerts).

**Capabilities today:** strong auth + RBAC, upload/feed/CCTV on one detection pipeline, incident lifecycle (severity/status/ack/resolve), notification ledger with retry and dedup, CSV/PDF export, auth-protected evidence, automated tests.

**Current limitations:** only the accident detector produces output (a heuristic); fire/smoke, weapon, violence await real weights; Telegram needs credentials; `?access_token=` leaks to logs; no post-crash recovery of `pending` notifications; no physical webcam in the environment.

### Elevator pitches

**30s:** "Sentinel-X is an AI surveillance hub: it watches cameras and uploads, detects emergencies — accidents, fire, weapons, violence — creates incidents with evidence, and fires alerts. The differentiator: detection runs on its own per-camera worker, generating events even with nobody watching, and every alert is recorded in an auditable ledger."

**1min:** "It's a FastAPI + computer-vision web system. Each video source gets a worker (`MonitoredSource`) that captures frames, runs the detectors, and broadcasts the annotated stream to as many operators as needed — one inference, broadcast to all. Detections become incidents with severity and a lifecycle (new → acknowledged → resolved), and notifications go through a retry queue with a ledger that distinguishes *detected* from *delivered* from *acknowledged*. Today the accident detector is active; the others await trained weights — and the system reports that honestly."

**2min:** add security: "JWT with mandatory claims and a strong secret required at boot; evidence only via authenticated routes; uploads validate content not extension; all covered by a 28-case test suite" — plus roadmap: "next step is supplying the real weights, a short-lived media token, and migrating to Postgres."

---
## PART 2 — Architecture

**Stack:** FastAPI 0.115 + Uvicorn + Jinja2 + vanilla JS/CSS (no build) · OpenCV + Ultralytics YOLO + Torch + NumPy · SQLAlchemy 2 + SQLite (WAL) · python-jose JWT HS256 + bcrypt · requests → Telegram API · fpdf2.

### High level
```
[Browser: Jinja pages + dashboard.js]
        │  HTTP/JSON + MJPEG + Bearer JWT
        ▼
[FastAPI app.py] ── routers: /auth /api/events /api/cameras /api/settings
   │      │                └─ deps: get_current_user / _media / require_admin, get_db
   │      ├─ upload → upload_handler (magic bytes+rate-limit) → MonitoredSource(file)
   │      ├─ cameras → CameraStreamManager → MonitoredSource(src)
   │      └─ video_feed → WebcamManager → MonitoredSource(0)
   ▼
[MonitoredSource thread/source] → shared DetectorManager → shared EventManager
   │                                   │                    ├─ Debouncer (TTL, bounded)
   │                                   │                    ├─ screenshot → static/screenshots
   │                                   │                    └─ listeners: log │ db→events │ alert→ledger+queue
   ▼                                   ▼                    ▼
[static/screenshots, static/uploads] [SQLite WAL]      [telegram worker → api.telegram.org]
```

### Communication
- **Front→Back:** JSON/`Auth.fetch` with Bearer; MJPEG via `<img src="...?access_token=">`.
- **Back→DB:** SQLAlchemy `SessionLocal` per request (`get_db`) + short sessions in workers/listeners; WAL + busy_timeout.
- **Back→AI:** direct in-process call — `detector_manager.detect_all(frame)` inside the worker.
- **Alerts:** listener → ledger row + `Queue` → `_send_worker` thread → Telegram.

### Pipelines
**Detection:** `read()` → every FRAME_SKIP → `detect_all` → `process_detections` → debounce → screenshot → `SecurityEvent` → persist → alert.
**CCTV:** camera row → `CameraStreamManager.get_or_start` → `MonitoredSource` → MJPEG subscribers; worker survives zero viewers; `active=false` stops, delete removes.
**Incident:** `new` →(ack)→ `acknowledged` →(resolve)→ `resolved`; resolve implies ack; both idempotent.
**Notification:** `pending` →(worker, up to 3×/2s)→ `sent` | `failed` (+`skipped` if disabled); `acknowledged_at` when the incident is acknowledged.

---
## PART 3 — Frontend

**Structure:** `templates/` index/login/register/dashboard + `static/js/auth.js` + `dashboard.js` + `css/style.css`.

- **Routing:** server-side (4 Jinja pages); the dashboard is the single post-login screen with internal sections (monitoring, history, cameras, settings).
- **Auth:** JWT in `localStorage`; `Auth.fetch` injects Bearer and redirects to login on 401. `<img>`/`<video>` use `?access_token=` (known limitation).
- **Dashboard:** stats polling, paged+filtered history (type, source, dates, confidence, status, severity), detail modal with screenshot, **Ack/Resolve/Review/Delete(admin)** actions, camera CRUD with `<img>` feed, cooldown/notify settings.
- **Upload:** `multipart` → `/upload`; lists `/uploads`; player points at authenticated routes.
- **Errors/loading:** `showError`, loading states on fetches; type/severity badges; persisted light/dark theme.
- **UI without backend:** none identified — every control has an endpoint (password reset issues a **log-only** token on the backend — the UI works, the delivery doesn't).

---
## PART 4 — Backend

**Entry:** `backend/app.py`. Startup: `init_db()` → active-camera workers → `log|db|telegram` listeners. Shutdown: `CameraStreamManager.stop_all()` + `WebcamManager.release()`.

**Config:** `config.py::Settings` via `python-dotenv` — **`JWT_SECRET_KEY` validated at import** (missing/placeholder/<32 → RuntimeError = fail-fast).

**Middleware:** `disable_asset_cache` (no-store on `/assets`).

**Deps:** `get_db`, `get_current_user`, `get_current_user_media` (header OR query), `require_admin`.

**Modules:** `auth/` (JWT+bcrypt+roles), `database/` (engine+CRUD+routers+ledger+cameras+settings+retention+export), `detection/` (Base+4 detectors+manager+shared singleton), `events/` (EventManager+Debouncer+shared), `telegram_bot/` (ledger+queue+worker), `utils/` (video_stream MonitoredSource+VideoStream, upload_handler, screenshot).

**Background workers:** `MonitoredSource` per active source + `telegram-alert-sender` (lazy daemon). Detection failures are logged without killing the stream; reconnect with backoff.

---
## PART 5 — AI/ML (the most honest section)

| Detector | Real implementation | Weights | State |
|---|---|---|---|
| Accident | Scene/motion **heuristic** (`accident_detector.py`) | — | **ACTIVE** `mode:"heuristic"` |
| Fire/Smoke | Custom YOLO (`fire_smoke_detector.py`) | `backend/models/fire_smoke.pt` **absent** | inert `available:false` |
| Weapon | YOLO (`weapon_detector.py`), thr 0.0015 | `data/Weapon_detect/best.pt` **absent** | inert |
| Violence | — | — | **stub** `[]` |

- **Uniform interface:** `BaseDetector.detect(frame) → [Detection{event_type, confidence, bbox, label}]`; `draw_detections` annotates.
- **Arbitration** in `DetectorManager`: weapon ≥0.05 suppresses accident; accident with bbox>25% of the frame & conf≥0.55 beats weak weapon — keeps one model's FP from hiding the other's TP.
- **GPU:** absent (`torch.cuda` false) → CPU; `FRAME_SKIP=5` is the load valve.
- **Status:** `/api/detectors` (admin) tells the truth: `weights_present`, `available`, `mode` — known gap: accident reports `available:null` (should say heuristic active).

### Concepts to explain
Object detection = finds **what** + **where** (bbox); classification = only "what". Inference = trained model applied to new data. Weights = learned parameters (`.pt`) — without them the model is an empty shell. Threshold = confidence cut-off. NMS = removes duplicate boxes. FP/FN: false alarm vs missed threat — only measurable with a labeled dataset (not done). Precision=TP/(TP+FP), Recall=TP/(TP+FN). FPS = frames/s processed. Accuracy depends on weights, lighting, resolution, occlusion, threshold.

---
## PART 6 — Upload → Incident

1. `POST /upload` (auth) → 2. rate-limit 10/min/IP → 3. allowed extension (img jpg/jpeg/png/bmp/webp · vid mp4/avi/mov/mkv/webm) → 4. **magic bytes** of the content → 5. ≤500 MB in 1 MB chunks → 6. safe uuid4 name in `static/uploads/` → 7. `MonitoredSource` opens the file as a `VideoStream` → 8. frames every FRAME_SKIP → 9. `detect_all` → 10. `process_detections` → debounce+screenshot+event → 11. DB + alert. Rejected files are removed — no orphans.

---
## PART 7 — Live CCTV

Registration: `POST /api/cameras` (admin, `name`+`source`). `source` = webcam index or path/URL; `resolve_source` converts digits→int.
`MonitoredSource` thread: `VideoStream.read()` → skip → detect → events → `cv2.imencode` once → `_cond.notify_all` → each subscriber gets the chunk.
- **Zero viewers:** worker keeps going — events grow (verified).
- **N viewers:** broadcast of the same chunk; no re-encode/re-inference.
- **Down/disconnect:** `_reconnect_attempts`/`_reconnect_delay` retry; detection failure logged without killing the stream.
- **Activate/deactivate/delete:** `PATCH /{id}/active` starts/stops the worker (feed → 409 inactive); DELETE stops worker + 404.
- **Duplicate:** `CameraStreamManager` keyed by id + lock.
- **Shutdown:** `stop_all()` sets `_stop` (no `join()` — nit R-2).
- **Limitations:** no viewer/camera cap; shared `DetectorManager` without a lock (latent); no dead-worker watchdog.

---
## PART 8 — Database

**SQLite** + SQLAlchemy 2; `DATABASE_URL` swaps to Postgres with no code change. Connections: `check_same_thread:false`, `timeout=15`, per-connection pragmas `WAL`+`busy_timeout=15000`+`synchronous=NORMAL`.

**Tables:**
- `users`: id pk · unique username/email · bcrypt hashed_password · role enum(admin,viewer) · is_active · reset_token+expires.
- `events`: id pk · event_type · label · confidence · timestamp · source · screenshot_path · reviewed · is_false_positive · **severity** · **status** · **acknowledged_at** · **resolved_at** · created_at. Indexes: `ix_events_type_timestamp`, `event_type`, `timestamp`, `status`.
- `cameras`: id pk · name · source · active · created_at.
- `system_settings`: single row id=1 · `cooldown_by_type`/`notify_by_type` JSON.
- `notification_ledger`: id pk · event_id · channel · recipient · status(pending/sent/failed/skipped) · attempts · last_error · created_at/sent_at/acknowledged_at.

**No FKs** (convention-based integrity — deliberate debt). **Migration:** `create_all` + additive `ALTER TABLE` + `CREATE INDEX IF NOT EXISTS` — preserves data. Per-operation transactions in CRUD (`commit/rollback`). 15s TTL cache on the settings maps with `update_settings` invalidation.

---
## PART 9 — Incident management

Detection →(passes threshold)→Detection →(passes debouncer)→`SecurityEvent` →`create_event`→ incident with deterministic `severity` (weapon→critical; fire/accident/violence→high; smoke→medium; high confidence can raise it) + `status:"new"`.
- Display: paged history, filters status/severity/type/source/dates/confidence.
- Ack: `new→acknowledged`+timestamp (+marks notifications). Resolve: →`resolved`+ts (implies ack). Idempotent; 404 missing; DELETE admin-only. No reopen (debt).
- Duplicates: debouncer per `(source,type,cooldown)`; identical records in different cooldown windows are valid separate incidents.

---
## PART 10 — Notifications

Telegram via `requests` → `sendPhoto`(screenshot) falling back to `sendMessage`.
**Flow:** listener dedups by `event_id` → `pending` ledger row → queue(max 200) → worker 3 attempts/2s/10s timeout → `sent`(`sent_at`) | `failed`(+`last_error`) | `skipped`(disabled/unconfigured).
**Distinct states:** queued(pending) ≠ sent(API accepted) ≠ delivered(real — **not** confirmable without a bot callback) ≠ acknowledged(stamped when the incident is acknowledged) ≠ failed.
**Limitations:** in-memory queue (crash → `pending` orphans, no sweep), no shutdown drain, placeholder credentials → `skipped`, no SMS/email/voice.

---
## PART 11 — Security

- **JWT:** HS256, `sub/role/exp/iat/iss` claims — decode **requires** the last three; strong secret required at boot.
- **Password:** bcrypt (never reversible). Reset: token+expiry, **log-only** delivery.
- **RBAC:** viewer reads; admin mutates/audits. Enforced by the `require_admin` dep.
- **Evidence:** `/api/media/{folder}/{file}` authenticated; traversal→404; no public mount.
- **Upload:** extension+magic bytes+size+rate-limit+safe name.
- **Auth endpoints:** Bearer or `?access_token=` (media) — **log leakage is a known risk (R-1)**.
- **Docs gating:** `/docs`+OpenAPI only under DEBUG. `/health` intentionally public.
- **Missing:** login rate-limit, lockout, action auditing, native HTTPS, persistent session/revocation.

---
## PART 12 — APIs
See `SENTINEL_X_API_REFERENCE.md` — full table generated from the decorators. Summary: `/auth/*` (7), `/api/events/*` (12), `/api/cameras/*` (5), `/api/settings/*` (2), `app` direct (pages, health, config-check, detectors, media, video_feed, stop/upload/uploads/uploaded-feed). Partially implemented: password-reset (no delivery).

---
## PART 13 — Performance & scale

- FRAME_SKIP=5 (1 inference per 5 frames); per-type cooldown via 15s cache; bounded debouncer; 1 broadcast worker/source.
- DB: WAL+indexes+pagination ≤200; settings per batch (was per-detection).
- Honest bottlenecks: shared CPU inference (real multi-camera unmeasured); SQLite under heavy writes; MJPEG costs encode CPU (1×/frame, fine) and bandwidth ∝viewers; screenshots/uploads grow on disk (manual retention).

---
## PART 14 — Errors & edge cases

| Case | Behavior |
|---|---|
| Wrong login | 401 `Incorrect username or password` |
| JWT expired/invalid/forged | 401; front redirects to `/login` |
| Insufficient role | 403 |
| Invalid upload | 400 detail; file removed |
| Camera offline/invalid URL | worker reconnects; feed without frames; no crash |
| No frames | stream idle; subscribers wait on `_cond` |
| Inference fails | logged + stream continues |
| Missing weights | detector `available:false`, returns `[]`, reported |
| DB failure | session rollback + 500 (no request retry) |
| Telegram down | 3 attempts → `failed`+error in the ledger |
| 2 users on same incident | idempotent transitions — last state wins, no error |
| N viewers 1 camera | shared broadcast |
| Restart | workers rebuilt for `active` cameras; **`pending` go stale (R-3)**; valid tokens survive (stateless) |
| Unexpected shutdown | daemon threads die; captures released via `stop_all` on graceful shutdown |

---
## PART 15 — Tests

`tests/test_critical_workflows.py` — **28 unittest cases**, isolated temp DB, `TestClient`, mocked Telegram. Cover: auth (5), media (6), upload (5), lifecycle (6), ledger (4), debouncer (2), detectors RBAC. `Ran 28 … OK`. **Not covered:** CCTV multi-viewer/stream, crash-recovery, rate-limit, DB failure, export.

---
## PART 16 — Deploy

`python -m uvicorn backend.app:app --host 0.0.0.0 --port 8000` · `.env`: `JWT_SECRET_KEY`(required, strong), `DATABASE_URL`, `TELEGRAM_BOT_TOKEN/CHAT_ID`, `DEBUG`, thresholds, `APP_HOST/PORT`. Frontend is served by the backend. `.pt` weights at the configured paths. Dev-only: DEBUG, SQLite, plaintext `.env`, host 0.0.0.0. Production: DEBUG=false, Postgres, HTTPS via proxy, secrets in a manager.

---
## PART 17 — Technical decisions

| Choice | Alternative | Why | Trade-off |
|---|---|---|---|
| FastAPI sync `def` | async/Flask | free OpenAPI + sync SQLAlchemy + cv2 | no native async |
| Jinja+vanilla | React/Vue | zero build, SPA unnecessary | poor UI scaling |
| SQLite+WAL | Postgres first | zero-ops dev; URL swap | limited writes |
| Per-source broadcast worker | thread/viewer | 1 capture+inference for N | live process state |
| Queue+ledger for alerts | synchronous send | pipeline never stalls + auditable | complexity + orphans |
| Stateless JWT | sessions | simplicity/scale | hard revocation + URL leak |
| stdlib unittest | pytest | no new dep | fewer fixture features |
| YOLO/Ultralytics | TF/ONNX | easy ecosystem, same CV stack | heavy on CPU; ONNX would be lighter |

---
## PART 18 — Limitations & future

**Implemented:** see `SENTINEL_X_IMPLEMENTATION_STATUS.md`. **Honest future:** real weights+benchmark · short-lived media token (R-1) · `pending` sweep (R-3) · `join()` on stop (R-2) · lock/per-worker detectors (R-4) · Postgres · email/SMS/escalation · metrics · E2E tests · FKs on migration.
