# ipcam service

!!! info "Status: planned (M1–M3)"

The Python service in this repo. One process, one worker thread per camera.

## Package layout (target)

```text
src/ipcam/
├── registry.py      # generic Registry[T]: @register, get/create/names, lazy entry points
├── events.py        # Severity (IntEnum), Frame, Event (key, title, to_dict)
├── config.py        # YAML + ${VAR:-default} expansion + validation
├── dispatcher.py    # cooldowns, severity filter, retries, snapshot attach
├── pipeline.py      # CameraWorker per camera: reconnect backoff, analysis_fps throttle
├── heartbeat.py     # Healthchecks.io ping while frames are flowing
├── cli.py           # run / test-notify / plugins / replay
├── gateways/        # MediaGateway backends: mediamtx, static (go2rtc later)
├── sources/         # frame sources (OpenCV: RTSP/MJPEG/file)
├── pose/            # Person (COCO-17 keypoints), PoseEstimator, backends
├── plugins/         # Plugin base, motion, inactivity, fall
└── notifiers/       # log, ntfy, Home Assistant webhook, Telegram
```

## Registries

Five registries share one generic implementation:

| Registry | Entry-point group | Built-ins |
|---|---|---|
| gateways | `ipcam.gateways` | `mediamtx`, `static` |
| sources | `ipcam.sources` | `opencv` |
| plugins | `ipcam.plugins` | `motion`, `inactivity`, `fall_detection` |
| pose backends | `ipcam.pose` | `yolo_openvino`, `yolo_ultralytics` |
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
fails at startup instead of being silently ignored.

## Frame flow

1. **Source** — opens the camera's URL from the
   [media gateway](media-gateway.md); a grabber thread always holds the *latest* frame of a live
   stream (stale frames are dropped, never queued). For files, timestamps come
   from media time so replays are deterministic.
2. **Worker** — samples at `analysis_fps` (e.g. 2–5 fps), reconnects with
   exponential backoff, and calls each plugin's `process(frame)`.
3. **Plugins** — return zero or more `Event`s.
4. **Dispatcher** — keyed by `(camera, plugin, event type)`: cooldown,
   minimum-severity per notifier, retries with backoff, JPEG snapshot attached.
5. **Notifiers** — deliver. URLs containing tokens are never logged.

## Plugins

- **motion / first activity** — frame-difference motion detector; emits
  "they're up" on the first sustained motion inside active hours each day.
- **inactivity** — alerts after *N* minutes without motion, counting only time
  inside configured active hours, so a night's sleep doesn't trigger a morning
  alert.
- **fall_detection** — see [Fall detection](fall-detection.md).

## REST API

!!! info "Status: planned (M2)"

ipcam exposes a small HTTP API (FastAPI) on the home network/tailnet, with
an OpenAPI schema at `/openapi.json` and **Swagger UI at `/docs`**. Planned
endpoints:

| Method & path | Purpose |
|---|---|
| `GET /health` | Liveness + per-camera frame status (used by the heartbeat and Docker) |
| `GET /cameras` | Camera catalog with live status (gateway readiness, last frame, privacy) |
| `GET /cameras/{id}/snapshot` | Latest frame as JPEG (on demand only) |
| `PUT /cameras/{id}/privacy` | Turn privacy mode on/off (stops analysis and snapshots) |
| `GET /events` | Recent events in `ipcam.event/v1` form |
| `POST /notify/test` | Same as `ipcam test-notify` |
| `GET /plugins` | Registered components |

Access is limited to the tailnet; mutating endpoints require an API token.

## Heartbeat

Pings Healthchecks.io on an interval **only while at least one camera is
delivering frames**. A dead phone battery, power cut, crashed service or lost
internet all stop the pings and Healthchecks alerts the family.

## Configuration

A single YAML file; secrets referenced as `${ENV_VAR}` or
`${ENV_VAR:-default}` and supplied via environment (never committed).
