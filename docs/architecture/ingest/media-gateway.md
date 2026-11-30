# Media gateway & protocols

!!! info "Status"
    **Built:** MediaMTX in the compose stack, and ipcam's `mediamtx` and
    `static` gateway backends. **Planned:** `go2rtc` backend.

The gateway is the boundary between the **camera side** and the **analysis
side**. Cameras talk to the gateway; everything else talks only to the
gateway. Adding a new kind of camera never touches ipcam.

## Default: MediaMTX

[MediaMTX](https://github.com/bluenviron/mediamtx) runs as a container on the
home machine. It is chosen because it is a single small binary, supports every
ingest protocol below (pull **and** push), has per-path authentication, and a
control API (v3) for listing paths and their readiness. See
[D-005](../decisions.md#d-005).

**go2rtc** (also embedded in Frigate) is a planned alternative. ipcam reaches
the gateway only through a small `MediaGateway` interface with its own
registry, so adding go2rtc is a new backend, not a redesign.

## Camera contract

A camera is anything that delivers **H.264 or H.265 video** (MJPEG tolerated)
over one of:

| Mode | Protocols | When |
|---|---|---|
| **Pull** — gateway connects to the camera | RTSP, HTTP MJPEG, (ONVIF for discovery) | Camera on the home LAN with a reachable stream URL |
| **Push** — camera connects to the gateway | SRT, WebRTC (WHIP), RTSP publish, RTMP | Camera off the LAN or behind NAT; pushes over Tailscale |

Push avoids opening router ports: remote cameras join the tailnet (or a
device next to them does) and publish to the gateway's tailnet address.
Prefer **SRT** on lossy links.

## Camera credentials

Many cameras put their stream behind a username/password challenge (RTSP
Basic/Digest auth, HTTP Basic). Each camera's credentials live in the
environment (`CAM_<ID>_USERNAME`, `CAM_<ID>_PASSWORD`, see `.env.example`)
and are configured as separate fields, never pasted into URLs in committed
files. They are URL-encoded when the source URL is built, and redacted from
logs. The gateway itself also requires credentials: one pair for readers
(ipcam, Frigate, HA) and one for publishing cameras.

## What ipcam gets

Each camera has one stable, authenticated URL on the gateway, keyed by its
camera id:

```text
rtsp://<gateway>:8554/<camera_id>
```

ipcam's [sources](../analysis/ipcam-service.md#frame-flow) read that URL; Frigate and
Home Assistant live view are further readers.

## `MediaGateway` interface (ipcam side)

```python
class MediaGateway(ABC):  # src/ipcam/gateways/base.py
    @abstractmethod
    def stream_url(self, camera: str) -> str: ...  # what sources open (read login embedded)

    def is_ready(self, camera: str) -> bool | None: ...  # delivering video? None = unknown
```

| Backend | `stream_url` | `is_ready` |
|---|---|---|
| `mediamtx` (default) | `rtsp://host:8554/<id>` | Control API `GET /v3/paths/get/<id>` → `available` (`online` is true even when the camera is unreachable; `ready` is deprecated) |
| `go2rtc` (planned) | `rtsp://host:8554/<id>` | `GET /api/streams` |
| `static` | URL taken verbatim from config (`urls: {camera: url}`) | `None` (unknown) |

The `mediamtx` backend URL-encodes the read credentials into the stream URL
and uses them for the API too; the API being unreachable yields `None`, a
`404` yields `False`. Readiness appears as `gateway_ready` in `GET /cameras`,
so "camera X stopped publishing" is distinguishable from "ipcam can't read".

## Our own formats

Video uses standard protocols. Two small things are ours, both versioned:

- **Camera catalog** — one YAML entry per camera (`id`, `name`, `room`,
  ingest mode and source URL or publish credentials, `privacy` flag,
  enabled plugins). It is the single source of truth; gateway config
  (and Frigate config, if used) is derived from it rather than hand-kept in
  parallel.
- **Event schema** `ipcam.event/v1` — the JSON that ipcam emits to Home
  Assistant webhooks, MQTT and other notifiers:

```json
{
  "schema": "ipcam.event/v1",
  "id": "3f6c…",
  "time": "2026-11-29T07:12:03Z",
  "camera": "living_room",
  "plugin": "fall_detection",
  "type": "fall.confirmed",
  "severity": "critical",
  "title": "Fall detected in Living room",
  "data": {"track_id": 7, "down_s": 30.0},
  "subject": "track:7",
  "has_snapshot": true
}
```

`subject` is optional (present only when a plugin sets it). Cooldowns are
per `(camera, plugin, type, subject)`, so one person's alert never suppresses
another's ([D-018](../decisions.md#d-018)).

Breaking changes bump the version (`v2`) and both are emitted during a
transition.
