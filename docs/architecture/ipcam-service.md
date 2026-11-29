# ipcam service

!!! info "Status"
    **Built:** registries, events, config, dispatcher, notifiers (M1);
    gateways, sources, motion detection, `first_activity` and `inactivity`
    plugins, camera workers, heartbeat, REST API (M2, in progress — tests
    and deployment wiring still being added). **Planned:** pose backends and
    `fall_detection` (M3), privacy mode (M5).

The Python service in this repo. One process, one worker thread per camera.

## Package layout

```text
src/ipcam/
├── registry.py      # generic Registry[T]: @register, package scan, lazy entry points
├── events.py        # Severity, Event (ipcam.event/v1)
├── frames.py        # Frame: image + capture time + motion results
├── config.py        # YAML + ${VAR:-default} expansion + pydantic validation
├── dispatcher.py    # severity routes, cooldowns, retries, parallel delivery
├── motion.py        # MotionDetector (frame differencing vs. running background)
├── pipeline.py      # CameraWorker per camera, CameraStatus, EventLog
├── heartbeat.py     # Healthchecks ping / fail
├── runtime.py       # builds and runs everything from the config
├── api.py           # FastAPI app (Swagger at /docs)
├── app.py           # notifier/dispatcher wiring
├── logs.py          # logging with secret redaction
├── cli.py           # run / check-config / test-notify / plugins
├── gateways/        # mediamtx, static (go2rtc later)
├── sources/         # opencv (RTSP/HTTP/file)
├── plugins/         # first_activity, inactivity (+ private _schedule, _motion helpers)
└── notifiers/       # log, ntfy, homeassistant, telegram
```

## Registries

Five registries share one generic implementation:

| Registry | Entry-point group | Built-ins |
|---|---|---|
| gateways | `ipcam.gateways` | `mediamtx`, `static` |
| sources | `ipcam.sources` | `opencv` |
| plugins | `ipcam.plugins` | `first_activity`, `inactivity` (`fall_detection` in M3) |
| pose backends | `ipcam.pose` | planned (M3): `yolo_openvino`, `yolo_ultralytics` |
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
fails at startup instead of being silently ignored. Plugins additionally
receive a `PluginContext` (camera id and name, instance name, household
timezone) as their first positional argument.

## Frame flow

1. **Source** (`opencv`) — opens the camera's URL from the
   [media gateway](media-gateway.md) with OpenCV's FFmpeg backend, RTSP over
   TCP. A grabber thread always holds the *latest* frame of a live stream
   (stale frames are dropped, never queued), so slow analysis never adds
   latency. Video files are read in order and stamped with media time, so
   replays are deterministic.
2. **Worker** (one thread per camera) — samples at `analysis_fps` (default 2),
   reconnects with exponential backoff (1 s → 60 s), runs the
   **motion detector once per frame** and attaches the result
   (`frame.motion`, `frame.moving`) before calling each plugin. A crashing
   plugin is logged and skipped; it never stops the camera.
3. **Plugins** — return zero or more `Event`s, usually with the frame
   attached as a JPEG snapshot.
4. **Dispatcher** — keyed by `(camera, plugin, event type)`: cooldown,
   minimum-severity per notifier, retries with backoff, JPEG snapshot attached.
5. **Notifiers** — deliver. URLs containing tokens are never logged.

## Plugins

### Motion detection

Each frame is downscaled (default width 320), converted to grey, blurred and
compared with a slowly adapting running-average background. The changed
fraction of pixels is `frame.motion`; at or above `min_area` (default 0.2 %)
the frame counts as `moving`. The background absorbs gradual light changes.
Plugins debounce further with *sustained motion*: movement must last a few
seconds, and still frames shorter than a gap tolerance (2 s) don't restart
the count.

!!! warning "Limits of pixel motion"
    Anything that changes pixels counts: a TV, a pet, curtains in a draught,
    and **the camera itself moving**. Such motion can keep `inactivity` from
    ever firing, or clear an alert with nobody there. In the M2 live test a
    camera nudge (view shifted ~20 px, exposure readjusted) changed 29 % of
    the pixels and sent a false "Movement again". No threshold separates that
    from a person: a shifted view changes more pixels than someone walking
    in. Pixel motion is therefore only a cheap trigger; presence will come
    from a person detector with tracking / optical flow
    ([D-014](decisions.md#d-014)).

### `first_activity` — "they're up"

Emits `activity.first_of_day` (info, with snapshot) on the first sustained
motion (`min_motion_s`, default 5 s) inside `window` (default
`05:00-12:00`), once per local day. Motion outside the window, such as a
night-time trip to the kitchen, is ignored.

### `inactivity`

Counts idle seconds **only inside `active_hours`** (default `07:00-22:00`)
and emits `inactivity.alert` (warning) after `minutes` (default 30):

- the count **restarts at the start of each active period**, so sleeping
  through the night never causes a morning alert, but not getting up does;
- gaps without frames longer than `max_gap_s` (30 s) are not counted, since a
  dead camera is the heartbeat's job;
- the first sustained motion after an alert emits `inactivity.cleared` (info);
- optional `repeat_minutes` repeats the alert while inactivity continues.

### `fall_detection`

Planned for M3; see [Fall detection](fall-detection.md).

## REST API

ipcam serves a small HTTP API (FastAPI) while `ipcam run` is active, with
an OpenAPI schema at `/openapi.json` and **Swagger UI at `/docs`** (use the
*Authorize* button with the API token).

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /health` | public | `ok`/`degraded` plus per-camera `connected` and frame age (Docker health check) |
| `GET /cameras` | token | Cameras with live state: gateway readiness, frames analysed, last frame and motion, last error, reconnects, plugins |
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
