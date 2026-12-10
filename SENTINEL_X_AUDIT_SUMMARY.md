# SENTINEL-X Audit Summary (Executive)

**Date:** 2026-12-10 · **Scope:** full codebase + live endpoint verification ·
**Detail:** see `SENTINEL_X_TECHNICAL_AUDIT_REPORT.md` · **Code modified:** none

## Verdict

**Well-structured prototype — NOT production-ready.** Clean layered design
(stream → detect → debounce → DB/Telegram listeners), but critical security
flaws, dormant flagship features, and missing spec-mandated workflows.

## Critical findings (verified, not theoretical)

1. **Authentication is bypassable today.** `.env` still uses the placeholder
   `JWT_SECRET_KEY=CHANGE_ME_IN_PRODUCTION` (also committed in
   `.env.example`). Forging an admin token with that public secret returned
   `200 OK` on protected APIs. → Rotate secret, fail startup on defaults.
2. **Registered CCTV cameras detect nothing.** `/api/cameras/{id}/feed`
   streams raw MJPEG via `VideoStream.mjpeg_frames()` — `DetectorManager` is
   never invoked (`camera_routes.py:97-101`).
3. **3 of 4 advertised detectors are inert.** Fire/smoke and weapon return
   `[]` (custom weights absent); violence is a stub; only accident works —
   via an unvalidated heuristic.
4. **Evidence and live feeds are public.** Verified `200` unauthenticated on
   `/uploads`, `/media/uploads/*`, `/media/screenshots/*`, `/stop_webcam`,
   `/video_feed`; anonymous users can also upload 500 MB files.

## High-priority findings

- Shared `VideoStream` means N viewers split the same frames (~1/N each).
- Telegram + DB writes run inside the streaming thread → ~24 s stalls/event.
- `journal_mode=delete` SQLite + per-event writes → lock contention →
  silently dropped events.
- Shared `track_history` across all streams → cross-contaminated accident
  tracking + memory growth.
- No stream reconnect/timeout/health; dead RTSP can block requests.
- Re-viewing uploads re-fires detection → duplicate incidents after cooldown.
- No admin bootstrap — DB contains viewers only; admin UI unreachable.
- No notification ledger: no delivery status, acknowledgement, escalation.

## Numbers

- **Confirmed bugs:** 11 (B-01–B-11 incl. 4 CRITICAL)
- **Potential risks / significant weaknesses:** 27 (B-12–B-38)
- **Recommended upgrades:** 9 architectural + 20 prioritised actions
- **Test coverage:** 0 test files

## Action items (condensed)

| Priority | Item |
|---|---|
| **P0** | Rotate JWT secret + reject placeholder; authenticate media/stream/upload surface; wire detection into camera feeds; gate phantom detectors in UI |
| **P1** | Async alert/event queue; frame broadcaster; SQLite WAL + single-writer; notification ledger with ack/escalation; admin bootstrap; per-source tracker state; escape innerHTML sinks; stream reconnection |
| **P2** | Upload dedup/result cache + retention; settings cache; Alembic; tz fix; magic-byte validation; rate limiting; evidence hashing + audit log |
| **P3** | Worker queues, GPU/ONNX, SMTP/SMS/dispatch provider, WS push, test suite + CI, labelled model benchmark |

## Modules needing testing before deployment

CCTV streaming/detection (untested + no detection wired), detection accuracy
(no labelled eval), notification delivery, auth/RBAC, upload edge cases,
multi-viewer/multi-camera concurrency, failure/recovery paths.

## What must be resolved before real deployment

Auth bypass, public evidence exposure, camera-feed detection, working
detectors (or honest capability statement), async non-blocking alerting with
a dispatch ledger, incident ack/escalation workflow, evidence integrity +
audit trail, stream fault tolerance — then a security re-test and load test.
