# Architecture overview

!!! info "Status"
    Design agreed, not yet built. See [Progress](../progress/index.md) for what
    exists today. Pages under *Architecture* describe the **target** design and
    mark anything not yet implemented.

## Tech stack at a glance

The system has two halves joined by standard protocols: a **camera side**
(anything that produces video) and an **analysis side** on a home machine.
A media gateway sits between them, so neither half knows about the other's
hardware.

| Component | Role | Runs as |
|---|---|---|
| **Cameras** — any device that streams video (IP camera, phone camera app, ONVIF device, …) | Video source: RTSP/HTTP pulled by the gateway, or pushed via SRT/WebRTC/RTSP | On the device |
| **[Media gateway](media-gateway.md)** — MediaMTX (go2rtc possible later) | Ingests every camera, authenticates, exposes one stable stream per camera | Docker |
| **[ipcam service](ipcam-service.md)** (this repo) | Analysis plugins (fall, inactivity, first activity), alert dispatch, heartbeat | Docker |
| **[Frigate](frigate.md)** (optional) | NVR: recording and person detection, reading from the gateway | Docker |
| **[Home Assistant](home-assistant.md)** | Family accounts, dashboard, push notifications, acknowledge/escalation, privacy mode | Docker |
| **[Tailscale](remote-access.md)** | Private network: family access and remote camera push, Google sign-in | Host daemon |
| **Healthchecks.io** | Dead-man's switch: alerts if heartbeats stop | External SaaS |
| **ntfy / Telegram** | Fallback alert channels independent of Home Assistant | External |

**Home machine:** analysis runs on an always-on Linux host **in the home**
that can run Docker — video never leaves the house. All services are
containers (no Home Assistant OS VM) to keep resource use modest enough for a
small machine such as an old laptop or mini PC. Concrete hardware used in
practice is described in [Example setup](example-setup.md).

## How the pieces work together

!!! tip "Diagrams"
    Hover a diagram for zoom and fullscreen controls; drag to pan,
    Ctrl/⌘ + scroll or pinch to zoom, double-click to reset.

```mermaid
flowchart LR
    subgraph cams["Camera side (any device)"]
        lan["LAN camera"]
        remote["Camera off the LAN"]
    end
    subgraph home["Home machine"]
        gw["Media gateway<br/>MediaMTX"]
        ipcam["ipcam service<br/>plugins → dispatcher"]
        frigate["Frigate<br/>(optional NVR)"]
        ha["Home Assistant"]
    end
    gw -- "RTSP pull" --> lan
    remote -- "SRT / WHIP push<br/>over Tailscale" --> gw
    gw -- "RTSP rtsp://gw/&lt;camera_id&gt;" --> ipcam
    gw -- RTSP --> frigate
    ipcam -- "event v1 JSON<br/>webhook / MQTT" --> ha
    ipcam -- push --> ntfy["ntfy / Telegram"]
    ipcam -- heartbeat --> hc["Healthchecks.io"]
    frigate -. clips .-> ha
    ha -- Companion app push --> phones["Family phones"]
    ntfy --> phones
    hc -- "no heartbeat" --> phones
    phones -- "Tailscale (Google SSO)" --> ha
```

1. The **media gateway** ingests every camera — pulling RTSP/HTTP from cameras
   on the home network, or accepting pushed streams (SRT, WebRTC/WHIP) from
   cameras elsewhere over Tailscale — and republishes each one at a stable
   URL keyed by camera id. Each camera serves exactly one client.
2. **ipcam** reads each camera's stream from the gateway, throttles to a low
   analysis rate, and feeds frames to the plugins enabled for that camera.
   Frigate, if used for recording, is just another reader.
3. Plugins emit **events** (e.g. `fall.confirmed`, `inactivity.alert`,
   `activity.first_of_day`) in a versioned JSON format. The dispatcher
   applies cooldowns and severity filters, attaches a snapshot, and sends them
   to the configured notifiers.
4. **Home Assistant** turns events into actionable push notifications for
   every family member, escalates if nobody acknowledges, and hosts the
   dashboard.
5. While cameras deliver frames, ipcam pings **Healthchecks.io**. Power,
   network or camera failure stops the pings and the family is told.
6. Family phones reach Home Assistant only over **Tailscale**; no router ports
   are opened.

## Design principles

- **Camera-agnostic.** Anything that speaks a standard video protocol can be
  a camera; only the gateway talks to devices.
- **Swappable everything.** Gateways, sources, plugins, pose backends and
  notifiers live in registries; third-party packages add more via entry
  points.
- **Ambient only.** Nobody wears a device. Bathrooms and bedrooms get radar,
  never cameras.
- **Fail loud.** Silence must never look like "all is well" — hence the
  heartbeat and multiple notification channels.
- **Pure, testable core.** Detection logic (e.g. `FallAnalyzer`) is pure
  Python, unit-tested with synthetic inputs, independent of models and video.

Deep dives: [Media gateway & protocols](media-gateway.md) ·
[ipcam service](ipcam-service.md) ·
[Fall detection](fall-detection.md) · [Frigate](frigate.md) ·
[Home Assistant](home-assistant.md) · [Remote access](remote-access.md) ·
[Decisions](decisions.md) · [Example setup](example-setup.md)
