# ipcam service

!!! info "Status"
    **Built:** registries, events, config, dispatcher, notifiers (M1);
    gateways, sources, motion detection, `first_activity` and `inactivity`
    plugins, camera workers, heartbeat, REST API (M2); detector stage with
    `motion` as a detector, `ipcam.sdk`, `ipcam.testing`, `ipcam new`
    (M2.5, [D-015](../decisions.md#d-015)); pose detectors, `tracker`,
    `fall_detection`, `ipcam replay` (M3). **Planned:** choosing the default
    pose model by measurement (M3); privacy mode (M5).

The Python service in this repo. One process, one worker thread per camera.

## Package layout

```text
src/ipcam/
├── registry.py      # generic Registry[T]: @register, package scan, lazy entry points
├── events.py        # Severity, Event (ipcam.event/v1)
├── frames.py        # Key[T]; immutable Frame: image + capture time + typed annotations
├── annotations.py   # standard vocabulary: MOTION (PEOPLE, TRACKS in M3)
├── config.py        # YAML + ${VAR:-default} expansion + pydantic validation
├── dispatcher.py    # severity routes, cooldowns, retries, parallel delivery
├── pipeline.py      # DetectorStage (ordering, wiring checks), CameraWorker, CameraStatus, EventLog
├── heartbeat.py     # Healthchecks ping / fail
├── runtime.py       # builds and runs everything from the config
├── api.py           # FastAPI app (Swagger at /docs)
├── app.py           # notifier/dispatcher wiring
├── logs.py          # logging with secret redaction
├── cli.py           # run / check-config / test-notify / plugins / new / replay
├── replay.py        # `ipcam replay`: clips through a camera's pipeline, labels, scoring
├── scaffold.py      # `ipcam new`: renders templates/<kind>/ into this repo or a package
├── sdk/             # stable public API for components (annotations, SustainedSignal, DailyWindow)
├── testing/         # fakes + contract tests for contributors (needs ipcam[testing])
├── gateways/        # mediamtx, static (go2rtc later)
├── sources/         # opencv (RTSP/HTTP/file)
├── detectors/       # motion, yolo_pose, yolo_pose_ultralytics, rtmo_pose, tracker
├── plugins/         # first_activity, inactivity, fall_detection
└── notifiers/       # log, ntfy, homeassistant, telegram
```

## Registries

Five registries share one generic implementation (M2.5 turns the planned
pose-backend registry into the general detector registry):

| Registry | Entry-point group | Built-ins |
|---|---|---|
| gateways | `ipcam.gateways` | `mediamtx`, `static` |
| sources | `ipcam.sources` | `opencv` |
| plugins | `ipcam.plugins` | `first_activity`, `inactivity`, `fall_detection` |
| [detectors](../detectors/index.md) | `ipcam.detectors` | `motion`, `yolo_pose`, `yolo_pose_ultralytics`, `rtmo_pose`, `tracker` |
| notifiers | `ipcam.notifiers` | `log`, `ntfy`, `homeassistant`, `telegram` |

Components register themselves with a decorator
(`@plugins.register("inactivity")`); **nothing lists them**. Each registry
knows its package (e.g. `ipcam.notifiers`) and, on first use, imports every
module in it that does not start with `_`, which runs the decorators. Adding
a built-in is just adding a module. Registries also track themselves, so
`ipcam plugins` lists every registry without a hardcoded table.

External packages declare entry points and are loaded lazily on first lookup.

```python
# src/ipcam/notifiers/pushover.py — no other file changes needed
@notifiers.register("pushover")
class PushoverNotifier(HttpNotifier):
    def __init__(self, *, user_key: str, app_token: str) -> None: ...
```
Constructors take **explicit keyword arguments**, so a typo in the YAML config
fails at startup instead of being silently ignored. Detectors and plugins
additionally receive a context (camera id and name, instance name, household
timezone) as their first positional argument. How to write one:
[Contributing](../../contributing/index.md).

## Frame flow

1. **Source** (`opencv`) — opens the camera's URL from the
   [media gateway](../ingest/media-gateway.md) with OpenCV's FFmpeg backend, RTSP over
   TCP. A grabber thread always holds the *latest* frame of a live stream
   (stale frames are dropped, never queued), so slow analysis never adds
   latency. Video files are read in order and stamped with media time, so
   replays are deterministic.
2. **Worker** (one thread per camera) — samples at `analysis_fps` (default 2),
   and reconnects with exponential backoff (1 s → 60 s). After a reconnect
   it calls `reset()` on every detector.
3. **[Detectors](../detectors/index.md)**: run once per analysed frame,
   in dependency order, and add typed annotations (`MOTION`, `PEOPLE`,
   `TRACKS`, …) to the frame.
4. **[Plugins](../plugins/index.md)**: read the annotations they declared
   in `requires`, and return zero or more `Event`s, usually with the frame
   attached as a JPEG snapshot. A crashing detector or plugin is logged and
   skipped; it never stops the camera. If something fails on every frame,
   the camera's status records since when, and the heartbeat and `/health`
   report it once that lasts longer than `max_frame_age_s` (failing loudly,
   since its alerts can't fire).
5. **Dispatcher** — keyed by `(camera, plugin, event type)`: cooldown,
   minimum-severity per notifier, retries with backoff, JPEG snapshot attached.
6. **Notifiers** — deliver. URLs containing tokens are never logged.

## Plugins

Plugins turn analysed frames into events. The plugin model, the shared
motion detector and every built-in plugin are described in
[Plugins](../plugins/index.md).

## REST API

ipcam serves a small HTTP API (FastAPI) while `ipcam run` is active, with
an OpenAPI schema at `/openapi.json` and **Swagger UI at `/docs`** (use the
*Authorize* button with the API token).

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /health` | public | `ok`/`degraded` plus per-camera `connected`, frame age and `analysis_failing_s` (Docker health check). `degraded` if a camera is disconnected or its analysis has been failing for longer than `heartbeat.max_frame_age_s` |
| `GET /cameras` | token | Cameras with live state: gateway readiness, frames analysed, last frame, last error (stream, or failing detectors / plugins; secrets masked), reconnects, plugins, and `detectors`: each instance's status, e.g. `{"motion": {"ratio": 0.0, "moving": false, "last_moving": "…"}}` |
| `GET /cameras/{id}/snapshot` | token | Latest analysed frame as JPEG (`503` until the first frame) |
| `GET /events?limit=&camera=` | token | Recent events (`ipcam.event/v1`) with delivery outcome, newest first |
| `POST /notify/test` | token | Same as `ipcam test-notify`; optional `severity`, `notifiers`, `snapshot` |
| `GET /plugins` | token | Components available in every registry |
| `PUT /cameras/{id}/privacy` | token | planned (M5): privacy mode |

Every endpoint except `/health` requires `Authorization: Bearer <api.token>`
(at least 16 characters; compared in constant time). Snapshots show the
inside of the home: expose the API on the LAN/tailnet only.

## Heartbeat

Every `interval_s` (60 s), ipcam reports to a Healthchecks.io-style ping URL
(the URL is a secret and is never logged):

| State | Request |
|---|---|
| every camera analysed a frame within `max_frame_age_s` (120 s) | `POST <url>` — healthy |
| any camera stale | `POST <url>/fail` with the stale cameras and their last error — **immediate** alert |
| any camera's analysis failing — a detector or plugin raised on every analysed frame for longer than `max_frame_age_s` | `POST <url>/fail` with `camera X: analysis failing for Ns: <last_error>` — **immediate** alert, because its alerts can no longer fire. Values from `${ENV}` and URL logins in the error are masked (`***`) |
| ipcam, server, power or internet down | nothing — the service alerts after its grace period |

During the first `max_frame_age_s` after start, failures are not reported so
cameras have time to connect.

## Configuration

A single YAML file; secrets referenced as `${ENV_VAR}` or
`${ENV_VAR:-default}` and supplied via environment (never committed).

```yaml
version: 1
timezone: Europe/Berlin            # household timezone for active hours
gateway:
  type: mediamtx
  username: ${GATEWAY_READ_USERNAME}
  password: ${GATEWAY_READ_PASSWORD}
cameras:
  livingroom:                      # id = gateway path: lowercase, digits, hyphens
    name: Living room
    analysis_fps: 2
    detectors:                     # run in dependency order
      motion: {threshold: 25, min_area: 0.002}
    plugins:
      first_activity: {window: "05:00-12:00"}
      inactivity: {minutes: 30, active_hours: "07:00-22:00"}
heartbeat:
  url: ${HEALTHCHECKS_PING_URL:-}  # empty = disabled
api:
  token: ${IPCAM_API_TOKEN}
```

A camera may set `source.url` (a direct stream or a video file) instead of
using the gateway.
