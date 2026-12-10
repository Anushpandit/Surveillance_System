# SENTINEL-X — Viva Question Bank

Format: **Q** → *technical answer* / *simple version* / *project example* / *where to verify* / **fup** = likely follow-up.

## A — Project (basic)

**Q: What is Sentinel-X?**
A web intelligent-surveillance system: captures video from webcams, IP cameras and uploads, runs threat detection, creates incidents with evidence, and fires Telegram alerts. / *A "monitoring center" that watches cameras and warns when it sees something dangerous.* / `/health` + live dashboard. / Verify: `backend/app.py`. **Fup:** which threats? → accident (active heuristic), fire/smoke, weapon, violence (awaiting weights).

**Q: What problem does it solve?**
Traditional CCTV needs a human watching screens — fatigue, slow reaction, no evidence/alert trail. It automates detection + response + record-keeping. **Fup:** does it replace the operator? → No — humans acknowledge (`ack`) and resolve; AI only alerts.

**Q: Target users?**
Gated communities, highways, factories, schools — any CCTV operation needing emergency alerting and organized evidence.

**Q: Current project state?**
**Secure and functional foundation**: strong auth, protected evidence, full pipeline, 1 active detector (accident-heuristic), others await real weights — the system **reports this honestly**. / Verify: `SENTINEL_X_IMPLEMENTATION_STATUS.md`.

## B — Objectives

**Q: Core objective?**
Reduce reaction time to video-detected emergencies: detect → record evidence → alert → manage the incident (ack/resolve).

**Q: Why not buy off-the-shelf?**
Full data control (local evidence), auditable code, no per-camera licensing, extensible threat types.

## C — Architecture

**Q: Draw the architecture.**
Browser (Jinja+vanilla JS) → FastAPI → [uploads/cameras → `MonitoredSource` workers → shared `DetectorManager` → `EventManager` → DB + alert queue] → SQLite WAL + Telegram. / Diagram in `bot.md` §5/§8. **Fup:** why a worker per source? → 1 capture+inference feeds N viewers.

**Q: Why FastAPI?**
Async, free OpenAPI, same Python process as the CV stack (cv2/torch).

**Q: Why threads instead of asyncio for video?**
`cv2.VideoCapture.read()` and inference are **blocking/CPU-bound** — real threads help with camera I/O; asyncio wouldn't help inference.

**Q: Stateless?**
The API is (JWT); the process holds live state: camera workers, alert queue, settings cache — which is why a crash leaves `pending` orphans (known limit).

## D — Frontend

**Q: Frontend stack?**
Jinja2 server-rendered + vanilla JS/CSS — **no framework/build**. Rationale: small project, zero toolchain, everything served by FastAPI. / `frontend/templates`, `static/js/dashboard.js`. **Fup:** migrate to React? → only if the dashboard becomes a heavy SPA; unnecessary today.

**Q: How does the JS authenticate?**
`Auth.fetch()` injects `Bearer` from localStorage; `<img src>` (can't send headers) appends `?access_token=` — backend accepts both (`get_current_user_media`).

**Q: Doesn't the URL token leak?**
It lands in access logs — **known limitation** (R-1); planned fix: short-lived media token. Knowing this unprompted is a good look.

**Q: Dashboard state?**
localStorage (JWT, theme) + in-memory; no state framework.

## E — Backend

**Q: Entry point & startup?**
`backend/app.py`: builds app, no-store middleware, routers; `startup` → `init_db()` + workers for `active` cameras; `shutdown` → `stop_all()`+webcam release.

**Q: How does MonitoredSource work?**
A thread owns the `cv2.VideoCapture`: every FRAME_SKIP frames → `detect_all` → `process_detections` → JPEG-encode **once** → `Condition.notify_all` per subscriber. N viewers = broadcast, not N captures. / `backend/utils/video_stream.py`. **Fup:** zero viewers? → keeps detecting (events grow).

**Q: Dependency injection?**
FastAPI `Depends`: `get_db` (per-request session), `get_current_user`, `get_current_user_media`, `require_admin`.

**Q: Logging?**
stdlib `logging` (newer modules) + legacy `print()` in detection paths — known debt.

## F — Python/FastAPI

**Q: Sync or async?**
Mostly sync `def` (FastAPI runs them in a threadpool) — correct for sync SQLAlchemy + blocking cv2.

**Q: `@app.on_event` vs lifespan?**
Uses `on_event` (older style, works; `lifespan` is the newer idiom — trivial refactor).

## G — Database/SQL

**Q: Why SQLite?**
Zero-ops, single file — right for this scope; `DATABASE_URL` already accepts Postgres with zero code change (SQLAlchemy). **Fup:** production-ready? → with WAL, yes for moderate load; heavy multi-writer → Postgres.

**Q: Tables?**
`users` (unique username/email, bcrypt hash, role, is_active, reset_token) · `events` (incident: type/conf/timestamp/source/screenshot/reviewed/false_positive/**severity/status/ack/resolve**) · `cameras` (name/source/active) · `system_settings` (single row: cooldown_by_type, notify_by_type) · `notification_ledger` (status/attempts/error/sent_at/ack).

**Q: No foreign keys?**
Correct — integrity by convention (`notification_ledger.event_id` is loose). Deliberate for simplicity; Postgres migration should add FKs.

**Q: Migrations?**
No Alembic: `create_all` for new tables + `_migrate_events_table` with additive `ALTER TABLE` + `CREATE INDEX IF NOT EXISTS` — **preserves existing data**.

**Q: WAL/busy_timeout for what?**
WAL = readers don't block writers (workers write events while the API reads); `busy_timeout` absorbs short contention; `synchronous=NORMAL` balances durability/speed. Proven: 80 writes/8 threads, zero locks.

## H — AI/ML

**Q: Which detectors exist and what does each really do?**
| Detector | Implementation | Today |
|---|---|---|
| Accident | **heuristic** (scene/motion) | **works** |
| Fire/Smoke | custom YOLO `fire_smoke.pt` | weights **absent** → inert |
| Weapon | YOLO `Weapon_detect/best.pt`, thr 0.0015 | weights **absent** → inert |
| Violence | — | **stub** `[]` |
Verify: `backend/detection/*`, `/api/detectors`. **Fup:** "so the AI doesn't work?" → *The whole pipeline works (detection→event→alert); what's missing is supplying trained weights — that's data+GPU time, not architecture.*

**Q: What is inference?**
Running the trained model on a new frame → list of `Detection{type,confidence,bbox}`.

**Q: What are "weights"?**
Learned network parameters (`.pt`); without them the model is an empty shell → detectors report `available:false`.

**Q: Confidence threshold?**
Minimum score to accept a detection — global 0.6, weapon 0.0015 (very low, inherited), accident 0.5. Below → discarded (avoids false positives).

**Q: Pre/post-processing?**
Pre: cv2 capture → BGR frame → model's internal resize. Post: NMS inside YOLO + **arbitration** in `DetectorManager` (strong weapon suppresses accident; broad accident >25% & ≥0.55 suppresses weak weapon).

**Q: False positive/negative?**
FP: alerted without a real threat — flaggable in the UI (`is_false_positive`). FN: real threat missed — only measurable with a labeled dataset (not evaluated yet — honest).

**Q: YOLO in one sentence?**
"You Only Look Once": one pass through the network returns all boxes+classes — fast enough for video.

**Q: GPU?**
`torch.cuda.is_available()` → False here → CPU. FRAME_SKIP=5 exists precisely to fit inference on CPU.

## I — OpenCV

**Q: cv2's role?**
Capture (`VideoCapture`), `FRAME_SKIP` throttling, JPEG encode for MJPEG, box drawing. / `utils/video_stream.py`, `screenshot.py`.

**Q: What is an MJPEG stream?**
A `multipart/x-mixed-replace` response — the server pushes sequential JPEGs; `<img>` renders it as "video". Simple, no player/WebRTC; cost: no audio, no temporal compression.

## J — Detection/Algorithms

**Q: How are repeat alerts prevented?**
`Debouncer`: `(source,event_type)` gets a cooldown (45s default, per-type via settings). **Fup:** memory? → expired keys evicted >512 (post-remediation).

**Q: How do multiple detectors coexist on a frame?**
`detect_all` concatenates + arbitrates (see H). Each detector exposes `detect(frame)→[Detection]` — uniform `BaseDetector` interface.

## K — CCTV/streaming

**Q: Stream vs frame vs inference?**
Stream = continuous MJPEG transport; frame = extracted image; preprocessing = selection (skip)+format; inference = model on the frame; annotated stream = frame re-encoded with boxes.

**Q: Camera goes down?**
Worker retries with backoff (`_reconnect_attempts/_reconnect_delay`); detection failure logged without killing the stream. Limitation: `stop()` doesn't `join()` (R-2).

**Q: N viewers on one camera?**
Subscribe to the same `MonitoredSource` — chunk encoded once, broadcast to all. **Fup:** limit? → no explicit cap; the real bottleneck is inference CPU, not viewers.

## L — Image/video

**Q: Why magic bytes not extension?**
Extension is text — `virus.exe`→`.jpg` would pass. Magic bytes validate the actual header content. Verify: `upload_handler.py` (tested: renamed exe → 400).

**Q: Accepted formats?**
Images jpg/jpeg/png/bmp/webp · videos mp4/avi/mov/mkv/webm · ≤500 MB · rate-limit 10/min.

## M — Auth & Security

**Q: Authentication vs authorization?**
AuthN = who you are (valid JWT); AuthZ = what you may do (viewer/admin role). `/config-check` illustrates: authenticated viewer → 403.

**Q: JWT structure?**
`header.payload.signature` — payload has `sub`(username), `role`, `exp`, `iat`, `iss="sentinel-x"`; HS256-signed with `JWT_SECRET_KEY` (≥32 chars required at boot). `decode` **requires** all 3 claims — a token without `exp` is rejected.

**Q: Hash vs encryption?**
bcrypt = one-way with salt (a password is never "decrypted"); JWT = signature (verifiable, not encrypted — never put secrets in the payload).

**Q: Why protect media?**
Screenshots/uploads **are evidence** — previously public (`/media` mount); now `/api/media/*` requires auth + path check (traversal→404).

**Q: Rate limiting?**
Only on upload (10/min/IP, in-memory). Missing on login → mapped improvement.

**Q: Remaining vulnerabilities?**
Honest: `?access_token=` in logs (R-1); no login rate-limit; no HTTPS on the dev server (solve at proxy); secrets in plaintext `.env`.

## N — APIs

**Q: How is it documented?**
FastAPI generates OpenAPI/`/docs` — **only under DEBUG**; hidden in production. Written reference: `SENTINEL_X_API_REFERENCE.md`.

**Q: Where's idempotency?**
`acknowledge`/`resolve` are idempotent (repeat → same state); notification dedup by `event_id`; `put_nowait`+ledger on the alert path.

## O — Incidents

**Q: Detection→Event→Incident→Evidence?**
Detection = raw model finding (bbox+conf). Event/Incident = persisted record after debounce (`events` row). Evidence = screenshot/upload tied to the incident. Ack/Resolve = human transitions.

**Q: Status cycle?**
`new → acknowledged → resolved` — ack and resolve idempotent; resolve implies ack; no "reopen" today (debt: would be `resolved→new` if needed).

**Q: Duplicates?**
The debouncer prevents creation; two "same" incidents in different cooldown windows are intentional separate records.

## P — Notifications

**Q: Why a queue?**
The old listener did synchronous HTTP ~24s worst-case per event — it stalled the pipeline. Now: write `pending`+enqueue (<0.5s) → worker retries 3×/2s → auditable `sent`/`failed`.

**Q: Is "sent" "delivered"?**
No — `sent` = Telegram API accepted; real delivery to the user needs bot callbacks (not implemented). The system **distinguishes** this explicitly.

**Q: If Telegram is down?**
3 attempts → `failed`+`last_error` in the ledger; queryable via `/api/events/{id}/notifications`. No alert-of-failed-alert yet (roadmap).

## Q — Performance/Scale

**Q: Bottlenecks?**
1) CPU inference — mitigated by FRAME_SKIP; 2) capture per source — 1 thread each (fine for few cameras); 3) SQLite — WAL helps, Postgres is the path; 4) settings-per-detection — fixed with 15s cache + per-batch fetch.

**Q: How many cameras?**
Honest: unmeasured; architecture scales linearly in threads, but shared CPU inference is the real ceiling — GPU/ONNX is the lever.

## R — Tests

**Q: Coverage?**
28 tests (unittest, temp DB, mocked Telegram) — auth, media, upload, lifecycle, ledger, debouncer, RBAC. **Missing:** CCTV multi-viewer, crash-recovery, rate-limit, DB failure. Framework: stdlib unittest (pytest can collect it too).

## S — Deploy

**Q: Production?**
Requires: strong `JWT_SECRET_KEY` (boot fails without), `DEBUG=false`, Postgres, Telegram credentials, HTTPS reverse proxy, and the real `.pt` weights. Dev-only: DEBUG, SQLite, `0.0.0.0` host, plaintext `.env` secrets.

## T — Limitations/future

**Q: Biggest limitation today?**
3 of 4 detectors without weights → "pipeline ready, brain missing" + media token in logs (R-1).

**Q: Next steps?**
Real weights+benchmark → short-lived media token → `pending` sweep → Postgres → metrics.

## ⚔ Expert-examiner challenges

1. **"Two viewers on the same camera — how many captures open?"** → One. `MonitoredSource` = 1 capture+inference; subscribers get the already-encoded chunk. Proof: events grow with **zero** viewers.
2. **"Why doesn't detection stall when Telegram fails?"** → The listener only writes `pending` and enqueues; the worker thread does the HTTP with retry — the detection pipeline never waits on the network.
3. **"How do you guarantee a disguised `.exe` doesn't become 'evidence'?"** → Per-format magic-byte validation + orphan-free rejection + rate-limit; a real exe → 400.
4. **"Your JWT is in the URL — doesn't that break security?"** → Mature answer: *yes, in server/proxy logs — a temporarily accepted limitation for `<img>` without headers; already mapped (R-1) with fix: short-lived media token or HttpOnly cookie.*
5. **"If the server crashes mid-queue?"** → *Today the `pending` rows go stale (R-3); that's exactly why the ledger exists — the recovery sweep is the next iteration.*
6. **"Prove it detects with nobody watching."** → the event counter grows with zero viewers — the worker detects on its own; the viewer only consumes the broadcast.
