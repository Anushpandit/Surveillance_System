# SENTINEL-X — Viva Preparation, Part 1 (Q1–Q10)

Every answer verified against the current source code. Status tags:
**[FULL]** fully implemented · **[PARTIAL]** partially implemented · **[STUB]** stub · **[NEEDS-WEIGHTS]** requires model files · **[NEEDS-CONFIG]** requires external configuration.

---

## Q1. Explain the complete architecture of Sentinel-X with a diagram.

### 1. Direct Viva Answer
"Sentinel-X is a three-layer system. The **presentation layer** is a Jinja-rendered dashboard with vanilla JavaScript that talks to the backend over JSON and MJPEG. The **application layer** is a FastAPI app in `backend/app.py` that exposes REST APIs, manages auth, and owns the video workers — each video source is handled by a `MonitoredSource` thread that captures frames with OpenCV, runs the shared `DetectorManager`, and broadcasts the annotated stream to any number of viewers. Detections flow through the `EventManager`, which debounces them, stores evidence, persists the incident, and enqueues a Telegram alert. The **data layer** is SQLite in WAL mode plus the filesystem for screenshots and uploads. A notification ledger records every alert's delivery state."

### 2. Detailed Technical Explanation
Request flow: browser → `Auth.fetch` (Bearer JWT) → FastAPI route → dependency (`get_current_user`) → CRUD → SQLAlchemy session → SQLite. Video flow: worker thread → `VideoStream.read()` → every `FRAME_SKIP`-th frame → `detect_all` → `process_detections` → screenshot + `SecurityEvent` → listeners (log, DB persist, alert enqueue). Alert flow: `pending` ledger row → `_send_queue` → `_send_worker` daemon → Telegram API → outcome written back.

### 3. Implementation in Sentinel-X
- Entry: `backend/app.py` (startup: `init_db()` + active-camera workers + listeners; shutdown: `stop_all()`).
- Routers: `auth/routes.py` (`/auth`), `database/routes.py` (`/api/events`), `database/camera_routes.py` (`/api/cameras`), `database/settings_routes.py` (`/api/settings`).
- Workers: `utils/video_stream.py::MonitoredSource`, `WebcamManager`, `CameraStreamManager`.
- Shared singletons: `detection/shared.py` (`get_detector_manager`), `events/shared.py` (`get_event_manager`).
- DB: `database/database.py` (engine, WAL pragmas, additive migration), `database/models.py` (`EventModel`, `NotificationModel`).
- Alerts: `telegram_bot/alert_sender.py` (ledger + queue + worker).

```mermaid
flowchart TD
    subgraph Client
        UI[Dashboard - Jinja + dashboard.js]
    end
    subgraph FastAPI["FastAPI app (backend/app.py)"]
        AUTH[auth router + JWT deps]
        EV[events router]
        CAM[cameras router]
        SET[settings router]
        MEDIA["/api/media/{folder}/{file}"]
        MS[MonitoredSource worker per source]
    end
    subgraph Pipeline
        VS[VideoStream - cv2]
        DM[DetectorManager - shared]
        EM[EventManager + Debouncer]
    end
    subgraph Data
        DB[(SQLite WAL - surveillance.db)]
        FS[/static/screenshots + static/uploads/]
        NL[(notification_ledger)]
    end
    TG[Telegram Bot API]

    UI -->|JSON + Bearer JWT| AUTH & EV & CAM & SET & MEDIA
    UI -->|MJPEG img tag| MS
    CAM & MS --> VS --> DM --> EM
    EM -->|persist| DB
    EM -->|screenshot| FS
    EM -->|enqueue| NL --> TW[telegram worker thread] --> TG
    MEDIA --> FS
```

### 4. Example from Sentinel-X
Opening `/dashboard` loads history via `GET /api/events/?limit=50` (Bearer), renders the live feed via `<img src="/video_feed?access_token=…">`, and each incident row gets Ack/Resolve buttons that PATCH `/api/events/{id}/acknowledge`.

### 5. Possible Examiner Follow-up Questions
- **"Why is there a worker per source instead of per request?"** Because inference is the expensive part — one worker detects once and broadcasts; N viewers never mean N inferences.
- **"What if two cameras detect simultaneously?"** Each has its own worker thread; they share `DetectorManager` — currently without a lock (documented latent risk R-4; harmless while only the accident heuristic runs).
- **"How does the front end reach protected media?"** `<img>` can't send headers, so it appends `?access_token=`; `get_current_user_media` accepts header or query.
- **"Where does state live?"** JWT (stateless auth) + process memory (workers, queue, caches) + SQLite (events, ledger, settings).

### 6. Important Technical Points
Composition root = `app.py` · shared singletons in `*/shared.py` · daemon worker threads · MJPEG `multipart/x-mixed-replace` · WAL SQLite · ledger separates *detected* from *delivered*.

---

## Q2. Complete workflow from video input to incident generation and notification.

### 1. Direct Viva Answer
"A frame travels: source → `VideoStream.read()` → every fifth frame → `DetectorManager.detect_all` → each `Detection` → `EventManager.process_detections` → per-type cooldown check in the `Debouncer` → annotate + save screenshot → build `SecurityEvent` → listeners run in order: log it, persist to `events` (which stamps severity/status and writes back `event_id`), enqueue a Telegram alert — the alert becomes a `pending` ledger row that a background worker delivers with up to 3 retries. The dashboard sees it on its next history poll."

### 2. Detailed Technical Explanation
```mermaid
sequenceDiagram
    participant Src as Source (cam/file/upload)
    participant MS as MonitoredSource
    participant DM as DetectorManager
    participant EM as EventManager
    participant DB as SQLite
    participant Q as Alert Queue/Worker
    participant TG as Telegram
    participant UI as Dashboard

    Src->>MS: cv2 read (frame)
    MS->>DM: every FRAME_SKIP-th frame
    DM-->>MS: Detection[] (type,conf,bbox)
    MS->>EM: process_detections(frame,dets,source)
    EM->>EM: cooldown map (1 DB read/batch) → Debouncer.should_fire
    EM->>EM: annotate + save_screenshot → SecurityEvent
    EM->>DB: save_event_to_db (severity,status=new; sets event_id)
    EM->>Q: send_telegram_alert → pending ledger + enqueue
    Q->>TG: sendPhoto/sendMessage (≤3 tries,2s apart)
    Q->>DB: ledger → sent|failed
    UI->>DB: GET /api/events → shows new incident
```
`FRAME_SKIP=5` and `ALERT_COOLDOWN_SECONDS=45` (per-type overridable) control load and spam.

### 3. Implementation in Sentinel-X
`utils/video_stream.py::MonitoredSource.run` → `detection/detector_manager.py::detect_all` → `events/event_manager.py::process_detections`/`_get_cooldown_lookup` → `events/debouncer.py::should_fire` → `utils/screenshot.py::save_screenshot` → `database/db_listener.py::save_event_to_db` → `telegram_bot/alert_sender.py::send_telegram_alert`/`_deliver` → `database/models.py` (`EventModel`, `NotificationModel`).

### 4. Example
A camera worker detects `accident` conf 0.7 → debouncer allows (first in 45s for that source+type) → screenshot `accident_<ts>.jpg` → events row (severity `high`, status `new`) → ledger `pending` → worker `sent` → dashboard shows the row on the next poll.

### 5. Follow-ups
- **"What if the same accident is detected 10 frames in a row?"** Debouncer blocks the rest — one incident per source+type per cooldown.
- **"Does alerting slow detection?"** No — the listener only enqueues (<0.5s); HTTP happens on the worker thread.
- **"What if the screenshot write fails?"** The listener is wrapped in try/except per listener; failure is logged and doesn't stop persistence.
- **"Can I change cooldown per threat?"** Yes — `system_settings.cooldown_by_type`, admin PATCH, 15s cache.

### 6. Important Technical Points
FRAME_SKIP · cooldown_by_type · `save_event_to_db` propagates `event_id` · queue is bounded (200) · `sent` = API accepted, not user-read.

---

## Q3. Major modules and their responsibilities.

### 1. Direct Viva Answer
"Six module families: **app root** wires everything; **auth** (JWT+roles); **database** (models, CRUD, routers for events/cameras/settings); **detection** (four detectors behind `BaseDetector` + arbitrating `DetectorManager`); **events** (`EventManager` + `Debouncer`); **telegram_bot** (ledger, queue, worker); plus **utils** (video capture workers, upload validation, screenshots) and a small **frontend** (Jinja + JS)."

### 2–3. Detailed + Implementation
| Module | Purpose | Key classes/functions | Status |
|---|---|---|---|
| `backend/app.py` | composition root, pages, media route, upload/feed endpoints | `on_startup`, `video_feed`, `upload`, `api_media` | FULL |
| `backend/auth/` | users, JWT, roles, reset | `UserModel`, `create_access_token`, `get_current_user(_media)`, `require_admin` | FULL (reset email = PARTIAL/log-only) |
| `backend/database/` | persistence + `/api/events|cameras|settings` | `EventModel`, `NotificationModel`, `CameraModel`, `crud.*`, `init_db` | FULL |
| `backend/detection/` | threat detectors + arbitration | `BaseDetector`, `DetectorManager.detect_all`, 4 detectors | PARTIAL (1 active, 2 NEEDS-WEIGHTS, 1 STUB) |
| `backend/events/` | detection→event pipeline | `EventManager.process_detections`, `Debouncer.should_fire` | FULL |
| `backend/telegram_bot/` | alert delivery + ledger | `send_telegram_alert`, `_send_worker`, `_deliver` | PARTIAL (no crash recovery) |
| `backend/utils/` | capture, uploads, screenshots | `VideoStream`, `MonitoredSource`, `CameraStreamManager`, `save_uploaded_file` | FULL |
| `frontend/` | dashboard UI | `auth.js::Auth.fetch`, `dashboard.js` | FULL |
| `backend/processing_loop.py` | headless runner | — | STUB/orphaned (unused) |

### 4. Example
`camera_routes.py` imports `CameraStreamManager` (utils) → `MonitoredSource` → `detection/shared` → `events/shared` → `database` — clean one-way module dependency.

### 5. Follow-ups
- **"Which module could you delete with least impact?"** `processing_loop.py` — it isn't imported by the app.
- **"Where does business logic live?"** `events/event_manager.py` (pipeline decisions) and `database/crud.py` (data rules/severity).
- **"Why shared singletons instead of one manager per worker?"** Model loading is heavy; one `DetectorManager` serves all sources. (Trade-off: shared state → R-4 note.)

### 6. Important Technical Points
Layered deps (routes→crud→models; worker→detection→events→listeners) · `shared.py` breaks circular imports · orphaned `processing_loop.py`.

---

## Q4. What happens internally when a user uploads a video?

### 1. Direct Viva Answer
"`POST /upload` requires a viewer-or-admin JWT → 10-uploads/minute per-IP rate limit → extension check → the handler streams the body in 1 MB chunks enforcing a 500 MB cap and inspects **magic bytes** — the real file signature — so a renamed executable is rejected → it's stored as `static/uploads/<uuid4><ext>` → the file is handed to a `MonitoredSource` that runs it through the same detect→event→alert pipeline as a live camera. Any rejected file is deleted — no orphans."

### 2. Detailed Technical Explanation
`dashboard.js` → `POST /upload` multipart → `get_current_user` dep → `_upload_rate_limit` → `save_uploaded_file`: ext in `ALLOWED_EXTENSIONS` (`.mp4 .avi .mov .mkv .webm` + images) → read+validate header magic bytes per format → write to `UPLOADS_DIR` with `uuid4` name → returns `{filename, stream_url}` → `VideoStream(file)` under `MonitoredSource` → frames → `detect_all` → `process_detections`.

### 3. Implementation
`backend/app.py::upload` (L285) → `utils/upload_handler.py` (`ALLOWED_*`, `MAX_FILE_SIZE_MB=500`, `UPLOAD_RATE_LIMIT_MAX=10`, `save_uploaded_file`, magic-byte checks) → `utils/video_stream.py` · `static/uploads/` · `GET /uploads` lists; `GET /video_feed/uploaded/{name}` serves the annotated stream; `GET /api/media/uploads/{name}` raw file.

### 4. Example
Uploading `crash.mp4` (real MP4) → 200 `{filename:"<uuid>.mp4"}` → annotated feed plays → an accident event may appear. Uploading `evil.jpg` containing `MZ\x90…` → **400**; uploading a truncated PNG → 400; uploading nothing → 400; a `.exe` → 400.

### 5. Follow-ups
- **"Why magic bytes and not Content-Type?"** `Content-Type` is client-supplied text; magic bytes prove the payload's real format — an exe renamed `.mp4` fails them.
- **"Is there a DB record per upload?"** No uploads table — files are filesystem-only; events reference the screenshot, not the upload.
- **"What prevents upload spam?"** In-memory per-IP limiter 10/60s → 429.
- **"Where do temp files live?"** No temp staging — streamed straight to the final uuid4 path; failures delete the partial file.

### 6. Important Technical Points
500 MB cap · 1 MB chunking · uuid4 names · orphan-free rejection · uploads share the exact same detection worker as cameras.

---

## Q5. How does the frontend communicate with the FastAPI backend?

### 1. Direct Viva Answer
"Two channels: **JSON via `Auth.fetch`** — a wrapper that attaches `Authorization: Bearer <jwt>` from localStorage to every API call and redirects to `/login` on a 401 — and **`<img>` tags for streams/evidence**, which can't send headers, so `dashboard.js` appends `?access_token=` and the backend's `get_current_user_media` accepts either form."

### 2. Detailed + 3. Implementation
- `frontend/static/js/auth.js::Auth.fetch(url, opts)` — token store, 401→redirect.
- `dashboard.js`: `GET /api/events/?<filters>` (history+filters), `GET /api/events/analytics/by-type` (stats), `PATCH /api/events/{id}/(acknowledge|resolve|review)`, `DELETE` (admin), `GET/POST/PATCH/DELETE /api/cameras/*`, `GET/PATCH /api/settings/`, `POST /upload` (FormData), `GET /uploads`.
- Media `<img src>`: `/video_feed?access_token=…`, `/api/media/screenshots/<file>?access_token=…`, `/api/cameras/{id}/feed?…`.
- Errors → `showError`; responses rendered into tables/modals/badges.

### 4. Example
Login stores the JWT → `loadHistory` fetches `/api/events/?status=new&limit=50` → builds `<tr>` per event with severity badge + Ack/Resolve buttons → Ack calls `Auth.fetch('/api/events/12/acknowledge',{method:'PATCH'})` → 200 → `refreshAll()` repaints stats+history.

### 5. Follow-ups
- **"How does it know which endpoint?"** Hardcoded per action in `dashboard.js` — no client generator needed at this size.
- **"What happens on token expiry?"** Next call returns 401 → `Auth.fetch` clears the token and redirects to `/login`.
- **"Is there a websocket?"** No — MJPEG for video, polling for data.
- **"How are large histories handled?"** Server-side pagination (`skip`/`limit≤200`) + filters.

### 6. Important Technical Points
`Auth.fetch` wrapper · Bearer vs `?access_token=` (R-1 log risk) · multipart upload · `multipart/x-mixed-replace` MJPEG · polling, not push.

---

## Q6. Which AI/ML algorithms and models are used?

### 1. Direct Viva Answer
"Four detectors behind one `BaseDetector` interface: **accident** — Ultralytics YOLO; if custom weights exist it runs them, otherwise (today) it uses **stock `yolo11n.pt` as a vehicle tracker plus rules** — that's the only working detector. **Fire/smoke** and **weapon** are custom YOLO models whose `.pt` weights are missing, so they're loaded-but-inert. **Violence** is a stub returning nothing. `DetectorManager` runs them all and arbitrates overlaps."

### 2–3. Detailed + Implementation
| Detector | File | Algorithm | Weights | Status |
|---|---|---|---|---|
| Accident | `accident_detector.py` | YOLO **custom** if `data/Accident_detect/best.pt` exists; else stock `yolo11n.pt` + **vehicle-tracking heuristic** | custom absent | **ACTIVE** (heuristic mode) |
| Fire/Smoke | `fire_smoke_detector.py` | YOLO custom | `backend/models/fire_smoke.pt` absent | NEEDS-WEIGHTS |
| Weapon | `weapon_detector.py` | YOLO custom, thr 0.0015 | `data/Weapon_detect/best.pt` absent | NEEDS-WEIGHTS |
| Violence | `violence_detector.py` | — | — | STUB |
| Arbitration | `detector_manager.py::detect_all` | strong weapon suppresses accident; broad accident>25%&≥0.55 wins | — | FULL |

`Detection{event_type, confidence, bbox, label}` in `base_detector.py`. `detector_status()` reports `available`/`mode`/`weights_present`.

### 4. Example
`GET /api/detectors` (admin) returns per-detector `weights_present:false`, `available`, `mode:"not loaded"` — the API itself admits the state.

### 5. Follow-ups
- **"So the AI doesn't work?"** The pipeline does — detector→event→alert end-to-end; missing are the trained weights (data problem, not architecture).
- **"Why YOLO?"** Single-pass object detection fast enough for CPU video; Ultralytics handles track+NMS.
- **"Could weights be dropped in later?"** Yes — same interface; put the `.pt` at the configured path and the detector activates.
- **"CPU or GPU?"** `torch.cuda` is false → CPU; FRAME_SKIP exists for that reason.

### 6. Important Technical Points
Uniform `detect()` interface · `available`/`mode` flags · arbitration rules · stock vs custom weights distinction.

---

## Q7. Explain the accident detection algorithm implemented in Sentinel-X.

### 1. Direct Viva Answer
"Today it is a **vehicle-tracking heuristic built on the stock YOLO model**, not a trained accident model. `yolo11n.pt` tracks vehicles across frames; for each track it keeps a 10-point centroid history and fires an accident in two cases: a **sudden stop** — velocity drops below 30% of a previously high speed — and a **collision overlap** — two tracked vehicles' boxes overlap with IoU above 0.3. If the trained weights at `data/Accident_detect/best.pt` are ever supplied, it switches to the real accident classifier."

### 2. Detailed Technical Explanation
`detect(frame)` fallback path: `model.track(frame, persist=True, classes=vehicle ids)` → per `track_id` store centroid history (max 10) →
- *sudden_stop:* `v_prev = velocity(h[-3],h[-2]) > 25` px/frame AND `v_cur = velocity(h[-2],h[-1]) < 0.3·v_prev` → `Detection("accident", min(0.9, conf+0.1), bbox, "sudden_stop")`
- *collision_overlap:* for every pair, `IoU(b1,b2) > 0.3` → `Detection("accident", 0.7, union_box, "collision_overlap")`
Then keep `d.confidence >= ACCIDENT_CONFIDENCE_THRESHOLD` (0.5).
Custom path `_detect_with_custom_model` emits only classes `{accident, crash, collision}` ≥ threshold.

### 3. Implementation
`backend/detection/accident_detector.py`: constants `VEHICLE_CLASSES`, `VELOCITY_DROP_THRESHOLD=25.0`, `OVERLAP_IOU_THRESHOLD=0.3`; methods `detect`, `_detect_with_custom_model`, `_velocity`, `_iou`, `_union_box`, `_vehicle_class_ids`; `self.model = YOLO(weights)`; `track_history` dict. Output → `EventManager`.

### 4. Example
A braking car: track `t=12` has v_prev 40 px/frame then v_cur 8 → `sudden_stop` conf min(0.9, conf+0.1) → debounce → event `accident` severity high.
A fender-bender: two vehicle boxes overlap IoU 0.45 → `collision_overlap` conf 0.7.

### 5. Follow-ups
- **"Why can it false-positive?"** Two parked/turning vehicles overlapping in 2-D, or braking in normal traffic → `collision_overlap`/`sudden_stop` without a real crash.
- **"Why keep the heuristic at all?"** It gives a working end-to-end demo and a baseline; the `available/mode` flags make the fallback explicit rather than pretending.
- **"What would make it better?"** The real custom weights (it auto-switches), temporal persistence of overlap, scene context.
- **"Velocity in what units?"** Pixels per processed frame (`math.hypot` of centroid deltas).

### 6. Important Technical Points
`track` + centroid history · two rules (velocity-drop, IoU) · threshold 0.5 · `mode` flips heuristic↔custom on weights presence · honest `available` reporting.

---

## Q8. Is accident detection a trained model or a heuristic?

### 1. Direct Viva Answer
"Currently a **rule-based heuristic on top of a pretrained-but-generic model**. Definitions: rule-based = hand-written conditions (our velocity/IoU rules); ML-based = model learned patterns from data (our planned custom `best.pt`); deep-learning = neural-net learning (YOLO itself). Sentinel-X uses generic YOLO to *see* vehicles and hand-written rules to *decide* an accident — the trained accident decision is the part that's missing."

### 2. Detailed
The model does perception (which vehicle, where); the rules do decision (did it crash). That's why `mode="heuristic"` today and `mode="custom"` only when `ACCIDENT_MODEL_PATH` exists — the code flips automatically.

### 3. Implementation
`accident_detector.py::__init__`: `self.using_custom_weights = settings.ACCIDENT_MODEL_PATH.exists()` → `self.mode = "custom" if … else "heuristic"` → `detect` dispatches to `_detect_with_custom_model` or the tracking rules.

### 4. Example
With no `best.pt`: `mode="heuristic"` and detections come only from `sudden_stop`/`collision_overlap`. Drop the file in and restart → `mode="custom"`, rules are bypassed.

### 5. Follow-ups
- **"Why build the heuristic at all?"** Working demo + baseline before training data exists; honest degradation.
- **"Advantage of a real model?"** Learns crash semantics (deformation, smoke, multi-frame context) → fewer FPs than geometry rules.
- **"Limitation of the heuristic?"** No understanding of *what* happened — only motion/overlap; lighting/framerate shift velocity numbers.
- **"Is the heuristic 'AI'?"** Fair to say: perception is a deep model, the decision layer is rules — a hybrid.

### 6. Important Technical Points
Rule-based vs ML vs deep-learning distinction · `using_custom_weights`/`mode` switch · heuristic = YOLO-track + geometry rules.

---

## Q9. How do fire, smoke and weapon detection work? Why are weights required?

### 1. Direct Viva Answer
"All three are **custom-trained YOLO detectors behind the same `detect(frame)` interface** — the code is complete, but the `.pt` weights aren't in the repo, so each reports `available:false` and `detect()` returns an empty list. The app still starts and everything else works — they simply produce zero detections. Weights are the learned parameters the model trained on real fire/weapon images; without them the network has no knowledge to apply."

### 2. Detailed
On init each checks `Path.exists()` for its configured weights → if missing, `available=False`, `mode="missing weights"`, no model load (post-remediation they no longer load the stock model as a misleading fallback) → `detect` → `[]`.

### 3. Implementation
- `fire_smoke_detector.py` → `backend/models/fire_smoke.pt`
- `weapon_detector.py` → `data/Weapon_detect/best.pt`, `WEAPON_CONFIDENCE_THRESHOLD=0.0015`
- `detector_manager.py` instantiates them; `detector_status()`/`/api/detectors` report the absence; startup unaffected.

### 4. Example
`GET /api/detectors` → `weapon.weights_present:false, available:false` — truthful. Feed still streams; events just never come from these detectors.

### 5. Follow-ups
- **"Does the app crash without weights?"** No — detectors guard and return `[]`; boot succeeds (verified live).
- **"Why is the weapon threshold 0.0015?"** Inherited low value meant to catch borderline weapon boxes; with real weights it would need tuning/validation.
- **"How to make them real?"** Supply+validate `.pt` files at the configured paths — the detector activates without code changes.
- **"Could they use yolo11n as-is?"** It doesn't know custom classes like 'weapon' — that's exactly why trained weights are needed.

### 6. Important Technical Points
`available`/`weights_present`/`mode` · fail-soft design · no fake fallback (bug 6 fix) · weights = learned knowledge, not config.

---

## Q10. What is the current implementation status of violence detection?

### 1. Direct Viva Answer
"Honest answer: it's a **stub**. `violence_detector.py` exists inside the architecture — it has `detect()`, reports `available:false`, `mode:'stub'`, and always returns an empty list. There's no model, no weights, no inference. It's wired so that when a real violence model is supplied it slots into the same pipeline untouched."

### 2. Detailed
Violence needs action/pose understanding over time — not covered by stock YOLO classes — so there's no honest fallback (unlike accident, which could at least track vehicles). Rather than fake it, it's a no-op.

### 3. Implementation
`backend/detection/violence_detector.py` — `available=False`, `mode="stub"`; `detect()` → `[]`. `DetectorManager` still calls it; `/api/detectors` reports it. Config has no `VIOLENCE_MODEL_PATH` → would need weights + path + threshold to activate.

### 4. Example
In `detect_all` the line `detections.extend(self.violence.detect(frame))` contributes zero items every frame — harmless pass-through.

### 5. Follow-ups
- **"Why keep a stub?"** Keeps the API and `detect_all` uniform; adding the real model later is a drop-in.
- **"What would a real violence detector use?"** Typically an action-recognition model (video/transformer or pose-based), not a single-frame YOLO — a bigger lift than the other weights.
- **"Is it advertised as working?"** No — `/api/detectors` and `detector_status` report `stub` truthfully.
- **"Any risk it produces phantom alerts?"** None — it returns `[]` unconditionally.

### 6. Important Technical Points
Stub ≠ broken — deliberate no-op · uniform interface lets future model drop in · honesty in status reporting · violence needs action-model, not generic weights.
