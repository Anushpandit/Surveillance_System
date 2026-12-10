# SENTINEL-X Technical Audit Report

**Audited codebase:** `D:\Surveillance_System` (FastAPI + YOLO surveillance system, "Sentinel-X")
**Audit date:** 2026-12-10 · **Method:** Full source review + live endpoint verification against a running local instance · **Code modified:** None

> Naming note: the repository implements the product described as "Sentinel-X"
> in the audit brief (AI surveillance + emergency detection). There is no
> police-station dispatch subsystem in the code — the notification channel is a
> single generic Telegram chat. This is treated as a functional gap, not a bug.

---

## 1. Executive Summary

**Overall condition:** functional prototype, not production-ready.

The codebase is cleanly layered (ingestion → detection → debounce → event
listeners) and readable, with a working JWT auth system, event history,
review workflow, exports, camera registry, and per-type alert settings.
However, the audit confirmed that several advertised capabilities are absent
or broken, and there are verified critical security flaws.

**Major concerns (all verified, not theoretical):**

1. **Auth bypass (proven).** `JWT_SECRET_KEY` in `.env` is still the
   placeholder `CHANGE_ME_IN_PRODUCTION`, which is committed to
   `.env.example`. I forged an admin JWT locally and was granted `200 OK` on
   `/api/events/` and `/auth/me`. Any protected endpoint is open to anyone.
2. **CCTV feeds run no detection.** The registered-camera feed endpoint streams
   raw MJPEG through `VideoStream.mjpeg_frames()`, which never invokes
   `DetectorManager`. The flagship "real-time CCTV monitoring with incident
   detection" does not detect anything on configured cameras.
3. **3 of 4 advertised detectors ship non-functional.** Fire/smoke and weapon
   return `[]` without custom weights (`data/` does not exist); violence is a
   stub returning `[]` unconditionally. Only accident detection functions
   (via a heuristic fallback).
4. **Evidence and media are public.** `/media/*`, `/static/*`, `/uploads`,
   `/video_feed*`, `/upload`, `/stop_webcam` require no authentication —
   verified live. Evidence screenshots, uploaded footage, and the live webcam
   are exposed; anonymous users can also write up to 500 MB per upload.
5. **No police-station/notification workflow.** Alerts go to one Telegram
   chat, synchronously inside the video-streaming thread, with no delivery
   record, acknowledgement, or escalation.

**Production readiness:** **Not ready.** The authentication, media exposure,
missing detection on camera feeds, and synchronous blocking design must be
fixed before any real deployment. See §10–11.

---

## 2. Project Architecture Overview

### Frontend

- **Stack:** Jinja2 templates + dependency-free vanilla JS/CSS. No framework,
  bundler, or build step. Templates: `frontend/templates/{dashboard,login,
  register,index}.html`; assets: `frontend/static/{js,css}` served at `/assets`.
- **Key files:** `static/js/auth.js` (`Auth` token wrapper + `Theme`),
  `static/js/dashboard.js` (whole dashboard incl. a JS-injected Settings view),
  `static/css/style.css` (CSS-variable light/dark design system).
- **`templates/index.html` is dead code** — no route renders it.

### Backend

- **Stack:** FastAPI 0.115, Uvicorn, SQLAlchemy 2.0 (SQLite default), bcrypt +
  python-jose JWT, OpenCV, Ultralytics YOLO, `requests` (Telegram), fpdf2.
- **Entry:** `backend/app.py` — mounts, page routes, MJPEG endpoints,
  event-listener wiring, lazy `DetectorManager` singleton.
- **Modules:** `auth/` (users, JWT), `database/` (events, cameras,
  system_settings, retention, export), `detection/` (4 detectors +
  manager + shared `Detection`/`BaseDetector`), `events/` (debounce,
  SecurityEvent, listener fan-out), `telegram_bot/`, `utils/` (streams,
  uploads, screenshots). `processing_loop.py` is an orphaned headless runner.

### AI/ML

- Ultralytics YOLO; stock `yolo11n.pt` (5.6 MB, committed) is the fallback for
  three detectors. Custom-weight paths: `backend/models/fire_smoke.pt`,
  `backend/models/violence.pt`, `data/Weapon_detect/best.pt`,
  `data/Accident_detect/best.pt` — **all absent**.
- Pipeline: `VideoStream.read()` flags every `FRAME_SKIP`-th frame →
  `DetectorManager.detect_all()` runs all four detectors + weapon/accident
  arbitration → `EventManager.process_detections()` → debounce → annotate →
  screenshot → listeners (console, DB, Telegram).
- Inference: synchronous, CPU-only (`torch.cuda.is_available()` → False),
  single batch size 1, inside Starlette threadpool workers.

### Database

- SQLAlchemy `create_engine(DATABASE_URL)`; SQLite `surveillance.db`,
  `journal_mode=delete` (verified — no WAL).
- Tables: `users`, `events`, `cameras`, `system_settings` (single-row JSON).
  No FK relationships. `init_db()` = `create_all` only — **no migrations**.

### External integrations

- **Telegram Bot API** (raw HTTP via `requests`; `python-telegram-bot` is
  installed but never imported). No SMTP/SMS/police API. Ultralytics may
  auto-download stock weights on first run.

### Complete incident workflow (as implemented)

```text
img/src feed ─► VideoStream.read() ──(every FRAME_SKIP-th)──►
DetectorManager.detect_all(frame) ─► EventManager.process_detections()
   ├─ Debouncer.should_fire(source, type, cooldown_from_db)
   ├─ annotate + save_screenshot → static/screenshots/<type>_<ts>_<uuid>.jpg
   └─ SecurityEvent → listeners:
        log_security_event · save_event_to_db · send_telegram_alert
History: /api/events (filter/page/review/delete) · export CSV|PDF ·
analytics · retention cleanup · settings · camera registry
```

---

## 3. Module-Wise Audit

### 3.1 Uploads (`/upload`, `/uploads`, `/video_feed/uploaded/{name}`)

**Works:** extension whitelist, UUID filenames (prevents collisions +
traversal-by-name), 500 MB streaming cap, empty-file rejection, path-traversal
guard on retrieval (`is_relative_to`), image → single annotated JPEG,
video → MJPEG at 25 fps, AVIF-in-.jpg passthrough for Safari.

**Issues:**
- **No authentication on any upload endpoint** (verified: `/uploads` → 200
  listing all filenames; `/media/uploads/*` → 200). Anonymous disk-fill and
  anonymous viewing of all uploaded footage.
- **Extension-only validation** — file *contents* are never checked. Verified
  code path in `upload_handler.py:21-26`. A text file named `.jpg` is stored;
  processing then fails at `cv2.imread` and the orphan file stays on disk
  forever (no cleanup for failed/invalid uploads).
- **Silent no-analysis path:** `.jpg`-named AVIF bytes are served raw with no
  detection (`app.py:257-259`) — upload "succeeds" but nothing is analysed.
- **Duplicate detection re-run on every view**: each GET re-executes inference
  and `process_detections`; after the 45 s debounce expires, re-viewing the
  same media creates **duplicate events** (`app.py:249-289`).
- **No dedup** of identical content (the workspace already contains 3 copies
  of one 1.6 MB mp4 and 2 copies of one 30 MB mp4 — same bytes, different
  UUIDs).
- Single-file uploads only; upload feedback is a text status, no real
  progress indicator.
- Corrupted video: `VideoStream` constructor raises → 400 (acceptable), but
  the file remains stored.

### 3.2 Detection (`backend/detection/`)

**Works:** clean `BaseDetector`/`Detection` contract; `DetectorManager`
orchestration with a thoughtful weapon-vs-accident arbitration (strong weapon
≥0.05 wins; broad accident box ≥25 % frame @ ≥0.55 wins; IoU>0.1 suppression);
colored annotation via shared `draw_detections`.

**Issues:**
- **Fire/smoke: inert** — returns `[]` when `backend/models/fire_smoke.pt` is
  missing (`fire_smoke_detector.py:28-29`); it is missing.
- **Weapon: inert** — same pattern at `weapon_detector.py:34-35`
  (`data/Weapon_detect/best.pt` missing). The multi-crop geometry filtering is
  real code, but dormant.
- **Violence: stub** — `confidence = 0.0` TODO; always `[]`
  (`violence_detector.py:43`). Yet `violence` appears in `THREAT_TYPES`, the
  dashboard filters, badges, and settings — a phantom feature.
- **Accident: only the heuristic fallback is active** — sudden-stop and
  IoU-overlap rules on stock YOLO vehicle tracking
  (`accident_detector.py:43-84`). Confidence is *manufactured*
  (`min(0.9, confidence+0.1)`, flat 0.7) — high false-positive risk;
  no labelled validation exists.
- **Three `YOLO("yolo11n.pt")` instances loaded** (fire_smoke, weapon,
  accident) → ~3× the model RAM for two disabled detectors
  (`detector_manager.py:14-18`).
- **Cross-stream state contamination:** `AccidentDetector.track_history` and
  `model.track(persist=True)` are shared across *all* sources through the
  singleton `DetectorManager`; track IDs from different videos mix, and the
  dict grows forever (per-source tracking + cleanup needed). Same for
  `ViolenceDetector.frame_buffer`.
- **Thread-safety:** multiple MJPEG workers call `detect_all` concurrently on
  shared detector instances; `track_history`/`frame_buffer` mutations are
  unprotected (lock exists only per-stream in `VideoStream.read`, not in
  detectors).
- Frame cadence: `FRAME_SKIP=5` ⇒ ~5 detection rounds/s on the 25 fps upload
  path — reasonable, but each round is 3-crop weapon + full accident track +
  fire/smoke on CPU.

### 3.3 CCTV / camera streaming (`backend/utils/video_stream.py`, `backend/database/camera_routes.py`)

**Works:** camera CRUD with admin gating, `resolve_source` (int index vs URL),
`CameraStreamManager` refcounting, release-on-disable/delete, webcam
shared-handle intent, 25 fps throttle, graceful `RuntimeError`→503 mapping.

**Issues:**
- **No detection on camera feeds** (`camera_routes.py:97-101` uses
  `mjpeg_frames` → `should_process` ignored). Cameras are view-only.
- **Competitive frame consumption:** one shared `VideoStream` per camera/
  webcam; every client's generator calls `read()` on the same capture, so N
  viewers split the frames (~1/N each) instead of receiving a broadcast copy.
  The refcount design shares the device but there is no fan-out buffer.
- **No reconnect/timeout/health handling:** `cap.read()` failure just ends the
  generator; dead RTSP endpoints can block in `cv2.VideoCapture(...)` during
  connect; no status beyond the `active` boolean.
- **Camera feed unreachable from the UI:** `GET /api/cameras/{id}/feed`
  requires a bearer token; `<img>`/`<video>` tags cannot send one — and the
  dashboard never renders camera feeds anyway.
- `/video_feed` hardcodes `source=0`; no camera selection on the main feed.

### 3.4 Events & incident management (`backend/events/`, `backend/database/`)

**Works:** `SecurityEvent` dataclass → `EventModel`; debounce per
`(source, event_type)`; per-type cooldown override from `system_settings`;
filtered + paginated history, distinct sources, analytics counts, review /
false-positive flag, admin delete, CSV + landscape-PDF export, retention
cleanup (dry-run default) + orphan-screenshot scan.

**Issues:**
- **Events lost silently under failure:** listener exceptions are caught and
  printed (`event_manager.py:67-73`); a locked SQLite write → event dropped.
- **No severity field, no acknowledgement/resolution workflow** — only
  `reviewed`/`is_false_positive` booleans. Spec's incident lifecycle
  (detected → acked → resolved) is absent.
- **Event timestamp = wall-clock processing time**, not position in the
  source video; no frame index stored — evidence cannot be located within
  the footage.
- **Debounce suppresses distinct incidents:** same-type detections >cooldown
  apart are needed to fire twice — in a long uploaded video, two separate
  accidents <45 s apart merge into one event.
- `Debouncer._last_fired` keyed by unique upload filenames → unbounded dict.
- Naive `datetime.now()` stored into tz-aware columns; `retention.py` must
  `replace(tzinfo=None)` to compensate — fragile.
- Filter logic duplicated verbatim between `get_events` and `count_events`
  (`crud.py:41-101`).

### 3.5 Notifications (`backend/telegram_bot/alert_sender.py`)

**Works:** per-type `notify_by_type` gate from DB, placeholder-detection for
unconfigured creds, photo-with-caption when a screenshot exists → text
fallback, 2 attempts / 2 s delay / 10 s timeout, never raises, test-message
helper, emoji-per-type captions.

**Issues:**
- **Synchronous inside the stream thread** — each alert can stall video for
  up to ~24 s (`event_manager.py:44` → `alert_sender.py:95-124`).
- **No delivery record**: the boolean return is discarded; there is no
  notification log, status (detected/queued/sent/acked), history, or
  escalation. A dropped alert is indistinguishable from a delivered one.
- **Only one destination**: a single `TELEGRAM_CHAT_ID`; no recipients,
  police-station registry, routing, or on-call concept.
- **Retries are shallow and in-memory**: restart = alert lost; no queue.
- Telegram creds currently placeholders → **all alerting silently disabled**
  (verified: `_is_configured` False → warns + skips).

### 3.6 Auth & users (`backend/auth/`)

**Works:** bcrypt (72-byte aware), HS256 JWT w/ `exp`, OAuth2 password flow,
`get_current_user`/`require_admin`, viewer-only self-registration, soft
deactivation checked per-request, one-time reset tokens, `to_dict()` hides
secrets.

**Issues:**
- **CRITICAL — placeholder JWT secret in use** (`config.py:17-19` + `.env`).
  Forged tokens verified working. Fix = real secret + fail-fast on defaults.
- **No first-admin bootstrap** — public register only yields `viewer`; the
  live DB has 2 viewers and 0 admins → all admin features unreachable without
  manual DB writes.
- Reset tokens stored **plaintext** and delivered only via INFO log.
- No token revocation/rotation; password reset does not invalidate sessions.
- No login rate limiting / lockout / MFA.

### 3.7 Frontend (`frontend/`)

**Works:** login/register flows, `Auth.fetch` bearer injection + 401 bounce,
view switching, stats, filterable/paged history, review/delete buttons, event
modal with screenshot, analytics bars, CSV/PDF download, settings + camera
admin (injected), theme toggle, responsive breakpoints, AVIF→JPEG client-side
normalization, empty/error states.

**Issues:**
- **Unescaped innerHTML sinks**: `camera.name`, `camera.source`, `e.source`,
  `e.label`, `data.sources` rendered raw (dashboard.js); camera fields are
  admin-supplied → stored XSS admin→all-viewers.
- JWT in `localStorage` → readable by any injected script.
- **No real-time updates**: stats/history refresh only on action/view-switch;
  new incidents never push to the dashboard. No camera-feed UI exists.
- Files are minified single-line → high edit risk; `?v=` cache-bust on
  dashboard.js despite no-store middleware.

---

## 4. Bugs and Issues Register

| ID | Module | Issue | Severity | Evidence / File Path | Recommended Fix |
|---|---|---|---|---|---|
| B-01 | Auth | JWT secret is public placeholder; forged token verified → full API access | CRITICAL | `.env`, `backend/config.py:17-19`; `.env.example` | Require non-default secret at startup; rotate; document |
| B-02 | CCTV | Camera feeds run **no detection** — `mjpeg_frames` never calls DetectorManager | CRITICAL | `backend/database/camera_routes.py:97-101`, `backend/utils/video_stream.py:74-101` | Route feeds through `processed_mjpeg_frames` |
| B-03 | Access control | Unauthenticated: `/video_feed`, `/stop_webcam`, `/upload`, `/uploads`, `/video_feed/uploaded/*`, `/media/*`, `/static/*` (all verified 200) | CRITICAL | `backend/app.py:46-52,184-289` | Require auth; keep `/media` behind signed/auth'd URLs |
| B-04 | Detection | Fire/smoke, weapon, violence non-functional out-of-box; only accident heuristic works | CRITICAL | `detection/fire_smoke_detector.py:28-29`, `weapon_detector.py:34-35`, `violence_detector.py:37-46` | Ship/verify weights or mark features unavailable in UI |
| B-05 | Streaming | Shared capture = competitive reads: N viewers each get ~1/N frames | HIGH | `utils/video_stream.py:50-64,114-203` | Fan-out: one reader → per-client frame queue |
| B-06 | Events | Telegram + DB writes block the MJPEG frame loop (up to ~24 s/event) | HIGH | `events/event_manager.py:44`, `telegram_bot/alert_sender.py:95-124` | Move listeners to a background queue/thread |
| B-07 | Detection | Shared `track_history`/tracker across streams + unbounded growth + unsynchronized access | HIGH | `detection/accident_detector.py:37,43-84` | Per-source tracker state, eviction, locking |
| B-08 | Database | SQLite `journal_mode=delete`, per-event session in stream thread → lock contention → silent event loss | HIGH | `database/database.py:16-23`, `db_listener.py`, verified `PRAGMA journal_mode` | Enable WAL; single writer queue |
| B-09 | CCTV | No reconnect/timeout/health state; dead RTSP blocks connect; failures end stream silently | HIGH | `utils/video_stream.py:42-64`, `camera_routes.py:92-101` | Capture timeouts, retry/backoff, status field |
| B-10 | Events | Re-viewing uploaded media re-runs detection → duplicate incidents after cooldown; timestamps are processing-time, no frame index | HIGH | `app.py:249-289`, `events/event_manager.py:34-44` | Cache analysis results per upload; record media-time offsets |
| B-11 | Auth | No admin bootstrap — all registrations are `viewer`; live DB has 0 admins | HIGH | `auth/routes.py:27-34`, `auth/crud.py:28-51` (verified DB) | First-user-admin rule or CLI seed |
| B-12 | Frontend | Stored XSS: `camera.name/source`, `e.source/label`, sources list rendered unescaped via innerHTML | MEDIUM | `frontend/static/js/dashboard.js` (`loadSources`, `loadHistory`, `loadCameras`, `openEventModal`) | `textContent`/escape helper |
| B-13 | Events | Per-detection DB session in cooldown lookup → query in hot loop | MEDIUM | `events/event_manager.py:47-64` | Cache settings in memory w/ invalidation |
| B-14 | Detection | 3× `YOLO("yolo11n.pt")` loaded for 2 disabled detectors | MEDIUM | `detection/detector_manager.py:14-18` | Lazy-load only enabled detectors/share model |
| B-15 | CCTV | Camera feed requires bearer token — `<img>` cannot send it; feed unusable from UI | MEDIUM | `database/camera_routes.py:79-103` | Signed stream URL or cookie/session auth for feeds |
| B-16 | Scalability | Each MJPEG stream pins a threadpool worker; ~40-worker limit → stream starvation | MEDIUM | `app.py:103-131` + Starlette default | Dedicated workers / async capture / process pool |
| B-17 | Uploads | Extension-only validation; corrupt/foreign content stored; AVIF-in-.jpg skips analysis silently | MEDIUM | `utils/upload_handler.py:15-51`, `app.py:249-273` | Magic-byte/probe validation + fail-state |
| B-18 | Storage | `static/uploads/` never cleaned → unbounded growth | MEDIUM | `database/retention.py` (events/screens only) | Add upload retention + orphan cleanup |
| B-19 | Notifications | No delivery persistence/ack/escalation; return value dropped; restarts lose alerts | MEDIUM | `telegram_bot/alert_sender.py`, `events/event_manager.py:67-73` | `notifications` table + queue + ack states |
| B-20 | Auth | Reset token stored plaintext, only logged (no email) | MEDIUM | `auth/crud.py:86-117`, `auth/routes.py:60-90` | Hash token; integrate mail provider |
| B-21 | Info disclosure | `/config-check` public; `/docs` public; `/uploads` filenames public | MEDIUM | `app.py:161-181,228-231` | Restrict to admin/debug-flag |
| B-22 | Security | No rate limiting/lockout on `/auth/login` | MEDIUM | `auth/routes.py:37-51` | Add limiter middleware |
| B-23 | Audit | No access/audit log for evidence views, exports, deletes | MEDIUM | repo-wide | `audit_log` table + middleware |
| B-24 | Evidence | No integrity protection — no hashing/immutability; `/media` serves raw bytes publicly | MEDIUM | `static/` mounts, `utils/screenshot.py` | SHA-256 manifest + authenticated evidence endpoints |
| B-25 | Events | `Debouncer._last_fired` unbounded (per-upload keys) | MEDIUM | `events/debouncer.py:17` | TTL eviction |
| B-26 | Data | Naive `datetime.now()` vs tz-aware columns; retention compensates by stripping tz | MEDIUM | `events/event_manager.py:37`, `database/retention.py:36-38` | Use `datetime.now(timezone.utc)` consistently |
| B-27 | Events | 45 s same-type debounce merges distinct incidents in long videos | MEDIUM | `events/debouncer.py`, `event_manager.py` | Track spatial/temporal incident identity, not just type |
| B-28 | Uploads | Anonymous 500 MB uploads → disk DoS | MEDIUM | `app.py:219-225` (part of B-03) | Auth + quota |
| B-29 | Lifecycle | Deprecated `@app.on_event("startup")`; no shutdown release of streams/models | LOW | `app.py:91-94` | `lifespan` handler + cleanup |
| B-30 | Concurrency | RTSP `VideoCapture` connect can block a request worker | LOW | `utils/video_stream.py:42-45`, `camera_routes.py:92-95` | Open with timeout in dedicated thread |
| B-31 | Frontend | No real-time event push; stale dashboard until manual refresh | LOW | `dashboard.js` (no polling/WS) | SSE/WebSocket or periodic refresh |
| B-32 | Exports | CSV fields unescaped → formula-injection if source/label crafted | LOW | `database/export.py:12-33` | Prefix dangerous leading chars |
| B-33 | Repo | Orphaned: `templates/index.html`, `processing_loop.py`, `frontend/venv/`, empty `frontend/package-lock.json`; unused deps `aiofiles`, `python-telegram-bot`, `pillow`; 5.6 MB `yolo11n.pt` committed | LOW | root listing, `requirements.txt` | Prune/move; trim requirements |
| B-34 | Consistency | `print()` used in several modules vs `logging` elsewhere | LOW | `app.py:79-83`, `detector_manager.py:14-19`, `event_manager.py:72-73` | Standardise on `logging` |
| B-35 | UX | `source=0` hardcoded; no multi-camera view; single-file uploads; no real progress bar | LOW | `app.py:193`, `dashboard.js` | Feature work |
| B-36 | Docs | `Rules.md` drift vs code (YOLO26 vs yolo11n, localStorage ban, async telegram) | LOW | `Rules.md`, `memory.md` | Reconcile docs or code |
| B-37 | API | `GET /api/events/export` allows viewers full-history export incl. PDF | LOW | `database/routes.py:131-167` | Confirm intended RBAC |
| B-38 | Config | `THREAT_TYPES` lists `violence` though detector is a stub → phantom settings/UI | LOW | `config.py:86`, `dashboard.html` | Gate types on enabled detectors |

*Severity legend: CRITICAL = system/security-critical · HIGH = major
functional/reliability · MEDIUM = perf/usability/maintainability ·
LOW = minor · (see §8 for gaps that are missing rather than broken).*

---

## 5. AI/ML Assessment

- **Pipeline shape is sound** (single `DetectorManager` facade, `Detection`
  DTO, per-type arbitration) but **coverage is 1/4 categories**: only
  accident has any working path, and it's the *heuristic* path
  (sudden-stop + overlap on stock vehicle tracking), not a trained model.
- **Confidence integrity:** fallback confidence is manufactured
  (`confidence+0.1` capped 0.9; flat 0.7 for overlap). Weapon threshold is
  0.0015 — tuned to a specific weak checkpoint; meaningless as a general
  cutoff and a known false-positive driver (hence the geometry filters).
- **No accuracy claims possible:** no labelled test set, no metrics, no
  evaluation harness exists. Any accuracy statement would be fabrication.
- **Resource model:** CPU-only torch; ~3 model instances resident; per-frame
  cost = 3-crop weapon + tracking accident + fire/smoke forward passes.
  One stream is feasible; "5–10 cameras" is **not** feasible on this design
  without hardware + architecture changes (theoretical, unmeasured).
- **State correctness:** shared `track_history`/frame buffers make results
  source-dependent — a correctness bug, not just perf.
- **Optimisation recommendations (in order):** per-source tracker state;
  lazy/singleton weight loading; disable dormant detectors; ONNX Runtime or
  OpenVINO export for CPU; optional CUDA torch build; batch crops; move
  inference out of the streaming thread into a worker pool with back-pressure;
  establish a labelled eval set + per-class precision/recall before any model
  replacement.

---

## 6. Security Assessment

| Area | State |
|---|---|
| AuthN | bcrypt + JWT solid in mechanics — **but signing key is the committed placeholder (proven forge)** |
| AuthZ | viewer/admin enforced via `require_admin`/`get_current_user` on API routes — **but media/stream/upload surface is entirely unauthenticated** |
| Sessions | 24 h tokens, no revocation; localStorage storage |
| Passwords | bcrypt ok; reset tokens plaintext + log-only delivery |
| Uploads | extension-only, no magic-byte/content checks, anonymous 500 MB |
| Evidence | no hashing, no access logging, public `/media`/`/static` |
| Injection | SQLAlchemy param'd (safe); **innerHTML XSS sinks** on admin-controlled camera fields; CSV formula injection (low) |
| Transport | no HTTPS/CSP/security headers/rate limiting; CORS unset (same-origin so acceptable) |
| Secrets | `.env` gitignored ✔; placeholder secret *in use* ✖; `/config-check` leaks config |
| Dependencies | versions pinned (good); `ultralytics>=8.4.0` unbounded upper; no vuln scan run |

**Evidence integrity verdict:** insufficient for legal/police use — files are
world-readable, mutable, unhashed, and there is no audit trail of who saw or
exported what.

---

## 7. Performance Assessment

*Theoretical unless marked verified.*

- **Verified:** SQLite `journal_mode=delete`; torch CPU-only; 3 YOLO
  instances; sync Telegram in stream thread; unauth media endpoints.
- **Stream-per-thread model** — each MJPEG generator holds a threadpool
  worker for its lifetime plus inference bursts; concurrent viewers *split*
  the same frames (B-05). 5–10 cameras + multi-viewer exceeds the design.
- **No queues/workers/caching** — every view of an uploaded file re-runs the
  full detector suite.
- **DB:** per-detection session in cooldown lookup; per-event session in the
  stream thread; `ix_events_type_timestamp` index exists (good); history
  pagination capped at 200.
- **Storage:** uploads unbounded; screenshots only removed via manual admin
  cleanup.
- **Recommended:** WAL + single-writer event queue; background worker pool
  for inference; fan-out broadcaster for shared captures; in-memory settings
  cache; upload retention; per-camera FPS budgets; (later) Redis/queue,
  ONNX/OpenVINO, GPU build, horizontal workers.

---

## 8. Missing Features and Functional Gaps

**Essential (spec-required, absent):**
- Detection on registered CCTV feeds (B-02) and multi-camera monitoring UI.
- Police-station registry, recipients, dispatch API (any of email/SMS/webhook).
- Notification delivery tracking: detected → dispatched → delivered →
  acknowledged; escalation for unacked critical events (B-19).
- Incident severity, acknowledgement, resolution lifecycle.
- Working fire/smoke, weapon, violence detection (B-04).
- Evidence integrity (hashing, immutable store, audit log) (B-23/24).
- Admin bootstrap (B-11).

**Recommended:**
- Reconnect/health for streams (B-09); dedup/result caching for uploads
  (B-10); real-time dashboard updates (B-31); uploads retention (B-18);
  rate limiting (B-22); migrations (Alembic); tests (none exist — §9 below).

**Optional:**
- Multi-file upload + progress UI; ONVIF/RTSP auth helpers; GPU support;
  mobile layout refinements; i18n.

**Testing gap (severe):** zero test files in the repo — no unit, API,
  stream, detection, or security tests. `Rules.md` mandates pytest per
  feature; this is unmet.

---

## 9. Recommended Architecture Upgrades

1. **Authenticated media layer** — protect mounts/streams; signed URLs or
   cookie session for `<img>` feeds. *Why:* closes the largest exposure.
   *Effort:* Medium.
2. **Event-bus + worker model** — `EventManager` listeners enqueued to a
   background dispatcher (thread pool → later Celery/RQ+Redis); detection on
   a bounded worker pool per camera. *Why:* removes stream stalls, enables
   retry/ack tracking. *Effort:* High.
3. **Broadcast capture** — one reader per source publishing to per-client
   queues. *Why:* fixes frame-splitting and multi-viewer cost. *Effort:* Med.
4. **Persistent notification ledger** — `notifications` table (status,
   attempts, ack) + recipient/station registry. *Why:* audit + escalation.
   *Effort:* Medium.
5. **Evidence vault** — hash-on-write, authenticated retrieval, audit log.
   *Why:* chain of custody. *Effort:* Medium.
6. **Per-source detector state + enabled-flag gating** — no phantom
   `violence`; weights verified at startup. *Effort:* Low-Medium.
7. **Alembic + WAL + `timezone.utc`** — schema evolution + write concurrency.
   *Effort:* Low-Medium.
8. **WebSocket/SSE event channel** — real-time incident push to dashboard.
   *Effort:* Medium.
9. **Test harness + CI** — pytest API/stream/detector smoke tests first.
   *Effort:* Medium.

---

## 10. Prioritised Action Plan

**P0 — immediate (blocks any real deployment)**
| # | Problem | Solution | Benefit | Complexity | Depends |
|---|---|---|---|---|---|
| P0-1 | Forged JWTs accepted | Rotate `JWT_SECRET_KEY`; fail startup on placeholder | Kills proven auth bypass | Low | none |
| P0-2 | Public media/streams/uploads | Auth on `/upload`, `/uploads`, `/video_feed*`, `/stop_webcam`, `/media` | Stops evidence exposure + disk DoS | Medium | P0-1 |
| P0-3 | Camera feeds have no detection | Feed `CameraStreamManager` frames through `processed_mjpeg_frames` | Activates flagship feature | Medium | B-15 auth story |
| P0-4 | Phantom detectors advertised | Gate `THREAT_TYPES`/UI on available weights; document required `data/` weights | Honest capability surface | Low | none |

**P1 — high priority**
| # | Problem | Solution | Benefit | Complexity | Depends |
|---|---|---|---|---|---|
| P1-1 | Stream stall per alert | Async listener queue (thread/executor) | Smooth video, no lost frames | Medium | none |
| P1-2 | Frame splitting across viewers | Broadcaster pattern per source | Correct multi-viewer | Medium | none |
| P1-3 | Silent event loss on DB lock | WAL + single-writer queue | No dropped incidents | Low-Med | none |
| P1-4 | No notification ledger | `notifications` table + status lifecycle | Audit + retry + escalation path | Medium | P1-1 |
| P1-5 | No admin user possible | First-user-admin / CLI seed | Unlocks admin features | Low | none |
| P1-6 | Cross-source tracker state | Per-source state + eviction + lock | Correct accident tracking | Medium | none |
| P1-7 | Stored XSS sinks | Escape/`textContent` renderers | Closes injection path | Low | none |
| P1-8 | No stream recovery | Reconnect/backoff + camera health | CCTV resilience | Medium | P1-2 |

**P2 — performance & reliability**
- Upload result caching + content-hash dedup; uploads retention policy.
- Per-detection settings cache; debouncer TTL.
- Alembic migrations; tz-consistent datetimes; lifespan shutdown.
- Magic-byte validation; orphan-upload cleanup; rate limiting.
- Audit log + evidence hashing.

**P3 — long-term**
- Worker queues (RQ/Celery+Redis), GPU/ONNX/OpenVINO, horizontal scaling,
  real SMTP/SMS/police-dispatch provider, WS push, full test suite + CI,
  labelled detection benchmark, Docker packaging.

---

## 11. Production Readiness Assessment

| Dimension | Verdict | Notes |
|---|---|---|
| Functional completeness | **Partial** | History/review/export/settings solid; CCTV detection, notifications, incident lifecycle incomplete |
| AI detection reliability | **Not ready** | 1/4 categories, heuristic-only, no eval data |
| CCTV processing | **Not ready** | No detection, no recovery, frame-split bug |
| Notification reliability | **Not ready** | Sync, unlogged, single chat, no ack/escalation; creds unset |
| Security | **Not ready** | Forged-token bypass + public media surface proven |
| Performance | **Not ready for scale** | Single-stream OK on CPU; multi-camera unproven/likely infeasible |
| Scalability | **Low** | thread-per-stream, no queues, SQLite delete-mode |
| Monitoring | **Minimal** | `/health` exists; no metrics/alerts/audit |
| Recovery / fault tolerance | **Weak** | no reconnects, no queues, events droppable |
| Testing | **Absent** | no test suite |

**Before real police/emergency deployment, at minimum:** P0-1..P0-4, P1-1..
P1-8, evidence integrity + audit trail, a real dispatch provider with
ack/escalation, labelled-model validation, and a security re-test.

---

*End of report. See `SENTINEL_X_AUDIT_SUMMARY.md` for the executive digest.*
