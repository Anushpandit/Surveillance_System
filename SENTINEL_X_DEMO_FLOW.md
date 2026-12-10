# SENTINEL-X — Demo Runbook (Viva)

Safe order: each step shows something that **works**; sensitive points have the honest answer ready.

## 0. Setup (5 min before)
```bash
cd D:\Surveillance_System
venv\Scripts\python.exe -m uvicorn backend.app:app --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000`. Have an admin and a viewer ready (registering on screen is instant).
⚠ If the server won't start: it's almost always a missing/weak `JWT_SECRET_KEY` in `.env` — that's **on purpose** (fail-fast). Show it as a security feature.

## 1. Login — *"security from the door"*
- **Do:** log in on `/login`. Then open DevTools → localStorage → show the JWT.
- **Explain:** HS256, `exp/iat/iss` claims, bcrypt hashing, boot aborts on weak secret.
- **If asked** "does the token leak in logs?" → *Today via `?access_token=` on `<img>` tags — known, documented limitation (R-1); the planned fix is a short-lived media token.*

## 2. Image upload — *"the full pipeline"*
- **Do:** monitoring tab → send a **real image** (JPG/PNG). Optionally a `.txt` renamed `.jpg` → rejected.
- **Internally:** `POST /upload` → magic-byte check → uuid4 → `static/uploads/` → `MonitoredSource` opens the file → frames → `DetectorManager` → (if it detects) debounce→screenshot→event.
- **Say:** rate-limit 10/min; corrupt/executable/empty → 400 with no leftovers.

## 3. Live feed + history — *"what it really detects"*
- **Do:** `/video_feed` (webcam) — if no physical webcam, show the upload feed. Then open **History**.
- **Explain:** `source`, `severity`, `status=new` columns, clickable screenshot (served via authenticated `/api/media/screenshots/`).
- **Key honesty:** *"Today only the accident detector produces output — and it's a **heuristic**, not a trained model. The others report 'missing weights' on `/api/detectors` instead of pretending to work."* — this is **intentional** and shows maturity.

## 4. Incident lifecycle — *"management"*
- **Do:** on a `new` event → **Ack** → becomes `acknowledged` (timestamp). **Resolve** → `resolved`. Click again to show idempotency.
- **Explain:** filters by status/severity/type/source/date; modal with bbox/screenshot; CSV/PDF export.

## 5. Notifications — *"auditable delivery, not fire-and-forget"*
- **Do:** `GET /api/events/{id}/notifications` (DevTools or `/docs` with DEBUG) → show the ledger.
- **Explain:** non-blocking queue → worker 3 attempts/2s → `sent`/`failed`+`last_error`; per-incident dedup; incident ack stamps `acknowledged_at`.
- **Honesty:** with placeholder `TELEGRAM_BOT_TOKEN` today it becomes `skipped`; with real credentials → `sent`.
- **If asked "what if the server crashes?"** → *"`pending` rows stay orphaned — known limitation (R-3); the recovery sweep is on the roadmap."*

## 6. Cameras — *"real CCTV"*
- **Do:** `/api/cameras` (admin) → create a camera pointing to **a video/file or index** (`source`). Activate → worker starts → open the feed (multiple tabs = same worker).
- **Explain:** one `MonitoredSource` per camera: single capture, single inference, broadcast to N viewers; **works with zero viewers** (events keep being generated — show the counter rising with no tab open).
- **Toggle off/on** → feed 409 inactive; delete → 404.

## 7. RBAC — *"viewer vs admin"*
- **Do:** log in as **viewer** → try `/config-check` (403), `/api/detectors` (403), delete event (403). Anonymous → everything 401.

## 8. Settings
- `/api/settings` → per-type cooldown (the debounce) + `notify_by_type` — change one and show the immediate effect (15s cache).

## Things that MAY fail in the demo + honest answer
| Symptom | Honest explanation |
|---|---|
| Empty/error webcam feed | No physical webcam in the environment → `cv2.VideoCapture(0)` fails; upload/camera-file feed works the same |
| `/api/detectors` shows `available:null` for accident | Reports pre-init; the heuristic is active — refinement already mapped |
| No Telegram alert | Credentials are placeholder → ledger `skipped` (by design, no real send) |
| `/docs` 404 | DEBUG=false hides the docs (security feature) |
| Only "accident" events | Only detector with output today; others await real weights — the code shows their status |

## Ready phrases
- **Architecture:** "One thread owns each source (`MonitoredSource`) — it detects, annotates once, and broadcasts to as many viewers as needed. Zero viewers ≠ zero detection."
- **Data:** "Event, notification and camera are separate tables; the ledger distinguishes *detected* ≠ *notified* ≠ *delivered* ≠ *acknowledged*."
- **Security:** "Evidence is never public; mandatory JWT with claims; uploads validate content, not extension."
