# SENTINEL-X Remediation Tracker

Controlled, one-at-a-time remediation of the audit findings in
`SENTINEL_X_TECHNICAL_AUDIT_REPORT.md`. Status values: NOT STARTED ·
IN PROGRESS · FIXED – PENDING APPROVAL · APPROVED · BLOCKED · ALREADY RESOLVED.

| ID | Issue | Priority | Status | Files Modified | Verification |
|---|---|---|---|---|---|
| 1 | Placeholder JWT secret → forgeable tokens | P0 | APPROVED | `backend/config.py`, `backend/auth/security.py`, `.env`, `.env.example` | Startup rejects missing/placeholder/short secrets; forged/expired/claimless tokens → 401; live roundtrip verified |
| 2 | Unauthenticated evidence/media access | P0 | FIXED – PENDING APPROVAL | `backend/auth/dependencies.py`, `backend/app.py`, `backend/database/routes.py`, `frontend/static/js/dashboard.js` | Anon → 401 on `/video_feed`, `/upload`, `/uploads`, `/stop_webcam`, `/api/media/*`; public `/static`+`/media` mounts removed (404); authed access + query-token `<img>` access verified |
| 3 | Insecure upload validation (extension only) | P0 | FIXED – PENDING APPROVAL | `backend/utils/upload_handler.py`, `backend/app.py` | Magic-byte checks per format; exe/corrupt/mismatched uploads → 400 w/o orphans; 10/min per-IP rate limit verified (429) |
| 4 | Other publicly accessible sensitive endpoints | P0 | FIXED – PENDING APPROVAL | `backend/app.py`, `backend/database/camera_routes.py` | `/config-check` admin-only; `/docs`/`/redoc`/`/openapi.json` gated on DEBUG; camera feed uses media-token dep; `/health` intentionally public |
| 5 | CCTV feeds not connected to detection | P0/P1 | FIXED – PENDING APPROVAL | `backend/utils/video_stream.py` (MonitoredSource, reworked WebcamManager/CameraStreamManager), `backend/detection/shared.py` (new), `backend/events/shared.py` (new), `backend/app.py`, `backend/database/camera_routes.py` | Broadcast worker per source; detection once per frame shared by viewers; events accumulated with 0 viewers (verified); feed 401 anon / 409 inactive; activate/deactivate/delete lifecycle verified |
| 6 | Missing/incomplete AI detectors | P0/P1 | FIXED – PENDING APPROVAL | `backend/detection/*.py`, `backend/detection/shared.py`, `backend/app.py` | Per-detector `available`/`mode` status; disabled detectors no longer load stock YOLO; `/api/detectors` (admin) + `/config-check` report truthful status — verified 200 admin/403 viewer |
| 7 | Incident lifecycle & event management | P1 | FIXED – PENDING APPROVAL | models.py, database.py, crud.py, routes.py, dashboard.js | PASS×10 — additive migration preserves data; severity/status defaults; ack/resolve transitions + idempotency; status/severity filters; 404/422 handling |
| 8 | Notification & alert reliability | P1 | FIXED – PENDING APPROVAL | `backend/telegram_bot/alert_sender.py`, `backend/database/models.py`, `backend/database/crud.py`, `backend/database/routes.py`, `backend/database/db_listener.py`, `backend/events/event.py` | PASS×8 — non-blocking enqueue (<0.5s); `notification_ledger` pending→sent/failed; 3-attempt retry w/ error capture; dedup per incident; `GET /{id}/notifications`; ack syncs `acknowledged_at`; 401/404 handling |
| 9 | CCTV processing & resource optimisation | P2 | FIXED – PENDING APPROVAL | `backend/events/debouncer.py`, `backend/events/event_manager.py`, `backend/database/system_settings_crud.py` | Debouncer evicts stale keys past max-cooldown horizon (bounded memory, verified); settings TTL cache (15s) + invalidation on update; cooldown map fetched once per frame-batch instead of per detection |
| 10 | Database & API performance | P2 | FIXED – PENDING APPROVAL | `backend/database/database.py`, `backend/database/models.py` | WAL mode + busy_timeout + synchronous=NORMAL verified live (`journal_mode=wal`); `ix_events_status` backfilled on existing DB; pagination already enforced (limit≤200) |
| 11 | Missing test coverage | P2 | FIXED – PENDING APPROVAL | `tests/test_critical_workflows.py` (new) | 28 stdlib-unittest cases — auth tokens, media security, upload validation, lifecycle, notification ledger (mocked send), debouncer, detector auth — all pass; isolated temp DB, no new deps |

## Session log

- Session 2 — **Bugs 2–11 all FIXED – PENDING APPROVAL.** Media/evidence
  auth + protected `/api/media/*`; magic-byte upload validation + 10/min
  rate limit; `/config-check` admin-only, docs gated on DEBUG; CCTV feeds
  rewired to broadcast `MonitoredSource` workers with shared detection
  (verified: events accrue with zero viewers); truthful detector
  availability via `/api/detectors`; incident lifecycle columns (severity/
  status/ack/resolve) via additive ALTER TABLE; notification ledger +
  queued retry worker + dedup + ack sync; debouncer bounded-memory
  eviction + settings TTL cache; SQLite WAL + busy_timeout + status
  index; 28-test unittest suite in `tests/` all passing.
- 2026-12-10 — Tracker created; Bug 1 started.
- 2026-12-10 — **Bug 1 FIXED – PENDING APPROVAL.** `config.py` now aborts
  startup on missing/placeholder/short `JWT_SECRET_KEY`; `security.py` adds
  `iss`/`iat` claims and requires `exp`/`iat`/`iss` on decode; `.env` rotated
  to a generated 64-char secret; `.env.example` documents generation. All
  existing tokens (including any forged with the old placeholder) are
  invalidated. A test user `audit_verify_u1` was created during verification.
