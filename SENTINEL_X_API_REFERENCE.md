# SENTINEL-X — API Reference

Base: `http://localhost:8000` · Auth: `Authorization: Bearer <JWT>` (media/stream also accept `?access_token=<JWT>` for `<img>`).
Roles: `viewer` (read) · `admin` (mutations + diagnostics). Table extracted from the current decorators.

## Pages & health

| Method | Endpoint | Purpose | Auth | Input | Output |
|---|---|---|---|---|---|
| GET | `/` | Dashboard (redirect/serves HTML) | public | — | HTML |
| GET | `/login`, `/register`, `/dashboard` | Jinja pages | public | — | HTML |
| GET | `/health` | Health check (dashboard polls it) | public | — | `{status:"ok"}` |
| GET | `/config-check` | Config diagnostics (no secret values) | **admin** | — | JSON flags: db url, telegram configured, detectors |
| GET | `/api/detectors` | Real per-detector status (`available`, `mode`, `weights_present`, path) | **admin** | — | `{initialized, detectors:{…}}` |

## Auth (`/auth`)

| Method | Endpoint | Purpose | Auth | Input | Output |
|---|---|---|---|---|---|
| POST | `/auth/register` | Create user (viewer) | public | JSON `{username, email, password}` | 201 `UserResponse` |
| POST | `/auth/login` | Login → JWT (HS256, `sub`=username, `role`, `exp/iat/iss`) | public | form `username`,`password` | `{access_token, token_type}` |
| GET | `/auth/me` | Current user | viewer+ | — | `UserResponse` |
| POST | `/auth/password-reset/request` | Issues reset token (**log-only**, no email sent) | public | `{email}` | generic msg |
| POST | `/auth/password-reset/confirm` | Change password with token | public | `{token,password}` | msg |
| PATCH | `/auth/users/{id}/role` | Change role | admin | `{role}` | `UserResponse` |
| DELETE | `/auth/users/{id}` | Deactivate user | admin | — | msg |

## Upload & media (all authenticated)

| Method | Endpoint | Purpose | Auth | Input | Output |
|---|---|---|---|---|---|
| POST | `/upload` | Upload image/video (magic-byte + 500 MB + rate-limit 10/min) | viewer+ | multipart `file` | `{filename, stream_url}`; processed via `MonitoredSource` |
| GET | `/uploads` | List uploads | viewer+ | — | `[{filename,…}]` |
| GET | `/video_feed` | Live webcam MJPEG (shared worker) | viewer+ | `?access_token=` ok | `multipart/x-mixed-replace` |
| POST | `/stop_webcam` | Stop webcam + reset debounce | viewer+ | — | `{status:"stopped"}` |
| GET | `/video_feed/uploaded/{filename}` | Annotated MJPEG/JPEG of an upload | viewer+ | safe path | stream |
| GET | `/api/media/{uploads\|screenshots}/{filename}` | **Authenticated evidence download/view** (only path) | viewer+ | — | file bytes; 404 missing/traversal |

## Events/incidents (`/api/events`)

| Method | Endpoint | Purpose | Auth | Input | Output |
|---|---|---|---|---|---|
| GET | `/api/events/` | Paged list | viewer+ | `event_type,start_date,end_date,min_confidence,max_confidence,reviewed,source,`**`status`**, **`severity`**,`skip,limit≤200` | `{total,events[]}` |
| GET | `/api/events/sources` | Distinct sources (for filter) | viewer+ | — | `[str]` |
| GET | `/api/events/analytics/by-type` | Count per type | viewer+ | — | `{type:count}` |
| GET | `/api/events/export` | Export CSV/PDF | viewer+ | same filters | file |
| GET | `/api/events/{id}` | Detail | viewer+ | — | event |
| PATCH | `/api/events/{id}/review` | Mark reviewed (+ optional `is_false_positive`) | viewer+ | `?is_false_positive=` | event |
| PATCH | `/api/events/{id}/acknowledge` | `new→acknowledged` (idempotent; syncs `acknowledged_at` on notifications) | viewer+ | — | event |
| PATCH | `/api/events/{id}/resolve` | `→resolved` (implies ack; idempotent) | viewer+ | — | event |
| GET | `/api/events/{id}/notifications` | Notification ledger for the incident | viewer+ | — | `{total,notifications[]}` |
| DELETE | `/api/events/{id}` | Remove incident | **admin** | — | `{deleted:true}` |
| POST | `/api/events/maintenance/cleanup` | Retention cleanup (preview/run) | **admin** | `?dry_run,days` | report |
| GET | `/api/events/maintenance/orphaned-screenshots` | Orphan screenshots | **admin** | — | list |

## Cameras (`/api/cameras`)

| Method | Endpoint | Purpose | Auth | Input | Output |
|---|---|---|---|---|---|
| GET | `/api/cameras/` | List cameras | viewer+ | — | `[{id,name,source,active,…}]` |
| POST | `/api/cameras/` | Register camera | **admin** | `{name,source}` | 201 camera |
| PATCH | `/api/cameras/{id}/active` | Enable/disable (starts/stops worker) | **admin** | `{active:bool}` | camera |
| DELETE | `/api/cameras/{id}` | Remove camera + stop worker | **admin** | — | — |
| GET | `/api/cameras/{id}/feed` | Live MJPEG (worker + detection) | viewer+ (`?access_token=` for `<img>`) | — | MJPEG; 409 inactive; 404 missing |

## Settings (`/api/settings`)

| Method | Endpoint | Purpose | Auth | Input | Output |
|---|---|---|---|---|---|
| GET | `/api/settings/` | Read `cooldown_by_type` + `notify_by_type` | viewer+ | — | JSON |
| PATCH | `/api/settings/` | Partial merge (invalidates TTL cache) | **admin** | `{cooldown_by_type?,notify_by_type?}` | settings |

## Key structures

```jsonc
// EventModel.to_dict()
{ "id":1, "event_type":"fire", "label":"…", "confidence":0.92,
  "timestamp":"…", "source":"cam1", "screenshot_path":"fire_x.jpg",
  "reviewed":false, "is_false_positive":false,
  "severity":"high", "status":"new|acknowledged|resolved",
  "acknowledged_at":null, "resolved_at":null, "created_at":"…" }
// NotificationModel.to_dict()
{ "id":1, "event_id":1, "channel":"telegram", "recipient":"…",
  "status":"pending|sent|failed|skipped", "attempts":1,
  "last_error":null, "created_at":"…","sent_at":"…","acknowledged_at":"…" }
```

**Errors:** `{"detail":"…"}`; 401 missing/invalid token · 403 insufficient role · 404 not found · 409 camera inactive · 422 validation · 429 upload rate-limit.

**Do NOT exist:** websocket, screenshot-listing endpoint, per-camera health, public stats API. `/docs`+`/openapi.json` only when `DEBUG=true`.
