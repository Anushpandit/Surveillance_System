# SENTINEL-X — Post-Remediation Verification Report

Verification-only audit performed after the first remediation cycle (Bugs 1–11).
Every item below was re-checked against the **live server** (`:8000`, running the
current code) and the **current source** — nothing is assumed from the tracker.

Status classes: `VERIFIED FIXED` · `PARTIALLY VERIFIED` · `REGRESSION FOUND` · `NOT VERIFIED`

---

## 1. Per-Bug Verification

| # | Finding | Status | Evidence |
|---|---|---|---|
| 1 | Placeholder JWT secret | **VERIFIED FIXED** | `config.py::_load_jwt_secret` aborts boot on missing/placeholder/<32-char secrets. `security.py` issues `exp`/`iat`/`iss` and requires all three on decode (`options={"require_exp",...}`, `issuer=`). Unit + live tests: forged-placeholder → 401, expired → 401, claimless → 401, tampered → 401, valid → 200. Secret never logged/returned. |
| 2 | Unauthenticated evidence/media | **VERIFIED FIXED** *(with residual risk R-1)* | Live sweep: `GET /api/events/` `/uploads` `/video_feed` `/api/media/*` `/api/cameras`, `POST /upload` `/stop_webcam` → all **401 anon**. Public `/static`+`/media` mounts gone; evidence only via authenticated `/api/media/{folder}/{file}` (404 for missing/traversal). Viewer vs admin enforced. |
| 3 | Extension-only upload validation | **VERIFIED FIXED** | Magic-byte checks in `upload_handler.py`: renamed-exe → 400, corrupt PNG → 400, empty → 400, bad ext → 400; valid JPG/PNG/MP4 → 200; burst → 429 at 10/min/IP; zero orphan files. Covered by suite tests. |
| 4 | Other public sensitive endpoints | **VERIFIED FIXED** | `/config-check` → anon 401 / viewer 403 / admin 200. `/docs` `/redoc` `/openapi.json` → 404 when `DEBUG=false` (suite), 200 when on. `/health` intentionally public. |
| 5 | CCTV feeds ran no detection | **VERIFIED FIXED** *(see R-2, R-4)* | `MonitoredSource` (`utils/video_stream.py`) owns one `cv2.VideoCapture` thread per source, calls `DetectorManager.detect_all` once per processed frame, fans one encoded MJPEG out to N subscribers. Verified: event count 1→2 with **zero viewers**; multi-viewer frames; 401 anon / 409 inactive / 404 deleted; reconnect loop (`_reconnect_attempts`/`_reconnect_delay`) present. |
| 6 | Missing/incomplete detectors | **PARTIALLY VERIFIED** | Disabled detectors no longer load stock YOLO (confirmed in `detector_manager` + detectors). **Status-accuracy gap:** `/api/detectors` returns `initialized:false`, `available:null`, `mode:"not loaded"` for **all four** — including `accident`, whose heuristic *does* run. The endpoint reports pre-init truth but understates the active heuristic; should report `available:true, mode:"heuristic"`. |
| 7 | Incident lifecycle | **VERIFIED FIXED** | Additive `ALTER TABLE` (`severity`,`status`,`acknowledged_at`,`resolved_at`) — existing rows preserved. Severity map deterministic (weapon→critical). `PATCH /{id}/acknowledge|resolve` idempotent; status/severity filters; 404/422 handled. 10/10 checks + suite. |
| 8 | Notification reliability | **PARTIALLY VERIFIED** | `notification_ledger` + non-blocking queue + 3-attempt retry + dedup + `GET /{id}/notifications` + ack-sync — all verified (8/8). **Gap R-3:** queue is in-memory, no startup sweep → `pending` rows orphaned on crash/restart are never retried. |
| 9 | Resource optimisation | **VERIFIED FIXED** | `Debouncer` evicts keys older than the max-cooldown horizon (bounded, verified 600→≤2). Settings TTL cache (15s) + `invalidate_settings_cache()` on write. Cooldown map fetched once per frame-batch (was per-detection session). |
| 10 | DB/API performance | **VERIFIED FIXED** | `PRAGMA journal_mode=WAL` confirmed live (`wal`), `busy_timeout=15000`, `synchronous=NORMAL`; `ix_events_status` backfilled on existing DB. **80/80 concurrent writes** across 8 threads, 0.12 s, zero locks. Pagination enforced. |
| 11 | Missing test coverage | **PARTIALLY VERIFIED** | `tests/test_critical_workflows.py` — **28/28 pass** on isolated temp DB, no new deps. Gaps: no CCTV multi-viewer/stream test, no crash-recovery (orphaned-notification) test, no rate-limit test, no DB-failure-injection test, no upload-content edge suite beyond basics. |

---

## 2. New Findings / Residual Risks

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| R-1 | **HIGH** | **JWT leaks into access logs.** `get_current_user_media` accepts `?access_token=` for `<img>` embedding; uvicorn logs the full request line — the complete JWT is written in plaintext. Captured live: `"GET /api/media/uploads/none.png?access_token=eyJhbGciOiJIUzI1NiIsInR5cCI6..." 404`. Same exposure via browser history, `Referer`, and any proxy/CDN logs. | `backend/app.py` access log; `backend/auth/dependencies.py::get_current_user_media` |
| R-2 | LOW | `MonitoredSource.stop()` sets `_stop` + notifies but **never `join()`s** the worker thread → shutdown/deactivate can return while the capture thread is still tearing down; daemon threads die mid-iteration on hard exit. | `backend/utils/video_stream.py` `stop()` ~L253 |
| R-3 | MEDIUM | **No crash recovery for notifications.** `_send_queue` is in-memory; on crash/restart, `pending` ledger rows are never requeued — they stay `pending` forever (verified: no `recover/orphan/stale` sweep in `alert_sender.py`). | `backend/telegram_bot/alert_sender.py` |
| R-4 | MEDIUM (latent) | Shared `DetectorManager.detect_all` is invoked from **multiple `MonitoredSource` threads with no lock**. Harmless today (only the accident heuristic is active), but once real YOLO weights load, concurrent `model()` calls on a shared Ultralytics object are not guaranteed thread-safe. | `detector_manager.py` (no lock); `video_stream.py` ~L198 |
| R-5 | INFO | Stray `frontend/package-lock.json` (no `package.json` exists — vanilla JS front end). Untracked, unrelated to remediation. | `frontend/` |

### Special-attention areas — verdicts
- **Worker lifecycle/shutdown:** `on_shutdown` stops camera workers + releases webcam ✓; threads are daemon + `_stop`-flagged; **no `join()`** (R-2); telegram worker has no drain (R-3).
- **Persistent jobs after crash:** ❌ none — pending notifications orphaned (R-3).
- **Race conditions:** event/notification creation is safe — listeners run sequentially per event; dedup check+insert is fine because the enqueue path is single-threaded per incident; concurrent DB writes pass 80/80.
- **Token leakage:** ❌ R-1 — query-string JWTs land in server/proxy/browser logs.
- **Detector status accuracy:** ⚠ reports `available:null`/`not loaded` even for the running accident heuristic.
- **Dedup/cooldown:** ✓ bounded debouncer + per-type cooldowns + per-incident notification dedup all verified.
- **DB migration compat:** ✓ additive `ALTER TABLE` + `CREATE INDEX IF NOT EXISTS`; existing rows untouched.

---

## 3. What Is NOT Verified
- Real fire/smoke/weapon/violence **weights** — still absent; endpoints now report this honestly, but actual inference quality is unverified by definition.
- **End-to-end Telegram delivery** — mocked only; never sent a real alert (per constraints).
- **Multi-camera load** under real streams — architecture verified with one test camera; 3+ concurrent cameras + real weights untested (R-4 compounds this).
- **R-1 impact scope** — where logs ship to in a real deployment (SIEM/stdout capture) is environment-dependent; the exposure is confirmed regardless.

## 4. Recommendations (do-not-implement, for next cycle)
1. **R-1:** replace long-lived JWT-in-URL with either a short-lived single-purpose media token (signed, ≤60 s) or an `HttpOnly` media cookie; alternatively scrub query strings from access logs.
2. **R-3:** add a startup sweep — requeue `pending` rows (bounded retries) or mark them `failed` with reason `interrupted`.
3. **R-2:** `thread.join(timeout)` in `MonitoredSource.stop()`.
4. **R-4:** guard `detect_all` with a lock, or give each worker its own detector instance once real weights ship.
5. **Bug 6 follow-up:** `/api/detectors` should surface the accident heuristic as `available:true, mode:"heuristic"`.
6. **Bug 11 follow-up:** add CCTV multi-viewer, crash-recovery, rate-limit, and DB-failure tests.

## 5. Compliance
No application source code was modified; no new features; no real alerts; no evidence touched; all probes used isolated/temp data. `bot.md` updated to reflect the new architecture.
