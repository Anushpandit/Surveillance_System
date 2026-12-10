# SENTINEL-X — Implementation Status

Honest classification verified against code and live behavior. **Nothing is assumed.**

## Implemented and working

| Area | What works |
|---|---|
| Authentication | Register/login, HS256 JWT with mandatory `exp`/`iat`/`iss` claims, bcrypt, `viewer`/`admin` roles, strong secret required at boot (fail-safe) |
| RBAC | `viewer` reads everything; admin-only mutations: delete event, maintenance, camera create/patch/delete, settings PATCH, `/config-check`, `/api/detectors`, user management |
| Upload | Extensions + **content** (magic bytes), 500 MB, uuid4 names, no orphans, rate-limit 10/min/IP |
| Detection pipeline | Frame→detector→debounce→screenshot→event→DB→alert; FRAME_SKIP=5; per-type cooldown from DB (15s cache) |
| **Accident detection** | Functional **heuristic** — the only detector producing output today |
| CCTV | `MonitoredSource`: 1 thread/camera, continuous detection **with zero viewers**, MJPEG broadcast to N viewers, reconnect with backoff, activate/deactivate/delete worker, autostart at boot |
| Incidents | Deterministic severity, status `new→acknowledged→resolved` idempotent, filters, review/false-positive, delete (admin), CSV/PDF export, paged history |
| Notifications | `pending→sent/failed/skipped` ledger + attempts + last_error, non-blocking queue, 3 attempts/2s, per-incident dedup, ack sync, history endpoint |
| Database | SQLite WAL + busy_timeout + synchronous=NORMAL, indexes (type+ts, status, timestamp), additive migration, pagination |
| Evidence | Screenshots + uploads protected by authenticated `/api/media/*` |
| Tests | 28 unittest cases, temp DB, all passing |
| Frontend | Full dashboard: live feed, history+filters+modal, Ack/Resolve, cameras, settings, light/dark theme |

## Partially implemented

| Item | State |
|---|---|
| Detector status API | Endpoint exists but reports `available:null` for accident (which **is** active) |
| Notification worker | Works, **but** no post-crash recovery (`pending` orphans) and no shutdown drain |
| MonitoredSource.stop | Signals stop, does **not** `join()` the thread |
| Password reset | Token generated + validated, but delivery is **log-only** (no email) |
| Fire/smoke + Weapon | Full YOLO code, **inert without the `.pt` weights**; detect zero today |
| Real multi-camera | Architecture ready; tested with 1 camera; no lock on shared DetectorManager |

## Stubbed / placeholder / non-functional

| Item | Reality |
|---|---|
| `violence_detector.py` | **Stub** — always returns `[]`; `mode:"stub"` |
| `fire_smoke_detector.py` | Missing `backend/models/fire_smoke.pt` → `available:false`, no inference |
| `weapon_detector.py` | Missing `data/Weapon_detect/best.pt` → inert |
| Accident trained model | `data/Accident_detect/best.pt` absent → uses **heuristic** (not trained YOLO) |
| `python-telegram-bot`, `aiofiles`, `PIL` | Installed, **not imported** |
| `backend/processing_loop.py` | Orphaned runner — not part of the app |

## Requires external configuration

| Item | Needed |
|---|---|
| Telegram alerts | Real `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` (placeholder today → alerts `skipped`) |
| Physical webcam | `cv2.VideoCapture(0)` — absent in current environment (feed → error/empty) |
| RTSP/IP cameras | Per-camera `source` (URL or index) |

## Known risks (see post-remediation report)

- **R-1 JWT in `?access_token=`** → written to server/proxy access logs / browser history.
- **R-3** `pending` notifications orphaned after crash (no boot sweep).
- **R-4** shared `DetectorManager` called from multiple workers with no lock (latent).
- SQLite under heavy multi-writer production load → path is PostgreSQL via `DATABASE_URL`.

## Honest roadmap (does not exist yet)

Real trained weights for fire/smoke/weapon/violence + benchmark · short-lived media token · `pending` boot sweep · email/SMS/audible alarm · alert escalation · metrics/monitoring · Postgres+pool in production · E2E tests (CCTV, crash-recovery).
