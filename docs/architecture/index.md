# Architecture overview

!!! info "Status"
    Ingest (MediaMTX), the ipcam service with the motion-based plugins, and
    alerting via ntfy / Telegram / Home Assistant webhooks are **built** (M1, M2).
    Fall detection (M3) and the Home Assistant side (M5) are planned. Each
    page marks what is not built yet; see [Progress](../progress/index.md).

## Layers

The system is organised in layers along the path video and alerts take.
Each layer only talks to its neighbours through standard protocols, so any
component can be swapped without touching the others.

| Layer | Job | Components |
|---|---|---|
| **Cameras** | Cameras | Produce video | Any device that streams video: IP camera, phone camera app, ONVIF device, … |
| **[Ingest](ingest/media-gateway.md)** | Take in every camera, authenticate, publish one stable stream per camera | Media gateway (MediaMTX; go2rtc possible later) |
| **Analysis** | Read streams, run detectors and plugins, dispatch alerts | [ipcam service](analysis/ipcam-service.md); optional [Frigate](analysis/frigate.md) NVR |
| ↳ **[Detectors](detectors/index.md)** | Turn pixels into facts: motion, people and keypoints, tracks | [`motion`](detectors/motion.md); M3: [`yolo_pose`](detectors/pose.md), [`tracker`](detectors/tracker.md) |
| ↳ **[Plugins](plugins/index.md)** | Turn facts into decisions and events | [`first_activity`](plugins/first-activity.md), [`inactivity`](plugins/inactivity.md); M3: [`fall_detection`](plugins/fall-detection.md) |
| **Alerting & access** | Reach the family, let them respond and look in | [Home Assistant](alerting/home-assistant.md), ntfy / Telegram, Healthchecks.io, [Tailscale](alerting/remote-access.md) |

Detectors and plugins are the analysis layer's two extension points;
gateways, sources and notifiers are the others. All of them follow one
model, described in [Contributing](../contributing/index.md).
[Decisions](decisions.md) records why each choice was made, across all
layers. Concrete hardware lives under
[Deployment → Example setup](../deployment/example-setup.md).

## Tech stack at a glance

The system has two halves joined by standard protocols: a **camera side**
(anything that produces video) and an **analysis side** on a home machine.
A media gateway sits between them, so neither half knows about the other's
hardware.

| Component | Layer | Role | Runs as |
|---|---|---|---|
| **Cameras** — any device that streams video (IP camera, phone camera app, ONVIF device, …) | Cameras | Video source: RTSP/HTTP pulled by the gateway, or pushed via SRT/WebRTC/RTSP | On the device |
| **[Media gateway](ingest/media-gateway.md)** — MediaMTX (go2rtc possible later) | Ingest | Ingests every camera, authenticates, exposes one stable stream per camera | Docker |
| **[ipcam service](analysis/ipcam-service.md)** (this repo) | Analysis | Analysis plugins (fall, inactivity, first activity), alert dispatch, heartbeat | Docker |
| **[Frigate](analysis/frigate.md)** (optional) | Analysis | NVR: recording and person detection, reading from the gateway | Docker |
| **[Home Assistant](alerting/home-assistant.md)** | Alerting & access | Family accounts, dashboard, push notifications, acknowledge/escalation, privacy mode | Docker |
| **[Tailscale](alerting/remote-access.md)** | Alerting & access | Private network: family access and remote camera push, Google sign-in | Host daemon |
| **Healthchecks.io** | Alerting & access | Dead-man's switch: alerts if heartbeats stop | External SaaS |
| **ntfy / Telegram** | Alerting & access | Fallback alert channels independent of Home Assistant | External |

**Home machine:** analysis runs on an always-on Linux host **in the home**
that can run Docker — video never leaves the house. All services are
containers (no Home Assistant OS VM) to keep resource use modest enough for a
small machine such as an old laptop or mini PC. Concrete hardware used in
practice is described in [Example setup](../deployment/example-setup.md).

## How the pieces work together

!!! tip "Diagrams"
    Hover a diagram for zoom and fullscreen controls; drag to pan,
    Ctrl/⌘ + scroll or pinch to zoom, double-click to reset.

```mermaid
flowchart LR
    subgraph cams["Cameras (any device)"]
        lan["LAN camera"]
        remote["Camera off the LAN"]
    end
    subgraph ingest["Ingest"]
        gw["Media gateway<br/>MediaMTX"]
    end
    subgraph analysis["Analysis"]
        ipcam["ipcam service<br/>plugins → dispatcher"]
        frigate["Frigate<br/>(optional NVR)"]
    end
    subgraph alerting["Alerting & access"]
        ha["Home Assistant"]
        ntfy["ntfy / Telegram"]
        hc["Healthchecks.io"]
    end
    gw -- "RTSP pull" --> lan
    remote -- "SRT / WHIP push<br/>over Tailscale" --> gw
    gw -- "RTSP rtsp://gw/&lt;camera_id&gt;" --> ipcam
    gw -- RTSP --> frigate
    ipcam -- "event v1 JSON<br/>webhook / MQTT" --> ha
    ipcam -- push --> ntfy
    ipcam -- heartbeat --> hc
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
2. **ipcam** reads each camera's stream from the gateway and throttles to a
   low analysis rate. **Detectors** annotate each frame (motion, people,
   tracks), and the **plugins** enabled for that camera read those annotations.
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
- **Swappable everything.** Gateways, sources, detectors, plugins and
  notifiers live in registries; third-party packages add more via entry
  points. The core knows no component by name.
- **Facts, then decisions.** Detectors produce typed annotations; plugins
  only read the ones they declare. A better detector improves every plugin
  that uses its facts, and plugins don't change.
- **Ambient only.** Nobody wears a device. Bathrooms and bedrooms get radar,
  never cameras.
- **Fail loud.** Silence must never look like "all is well" — hence the
  heartbeat and multiple notification channels.
- **Pure, testable core.** Detection logic (e.g. `FallAnalyzer`) is pure
  Python, unit-tested with synthetic inputs, independent of models and video.

Deep dives, by layer: **Ingest** — [Media gateway & protocols](ingest/media-gateway.md) ·
**Analysis** — [ipcam service](analysis/ipcam-service.md), [Frigate](analysis/frigate.md) ·
**Detectors** — [overview](detectors/index.md), [`motion`](detectors/motion.md), [`yolo_pose`](detectors/pose.md), [`tracker`](detectors/tracker.md) ·
**Plugins** — [overview](plugins/index.md), [`first_activity`](plugins/first-activity.md),
[`inactivity`](plugins/inactivity.md), [Fall detection](plugins/fall-detection.md) ·
**Alerting & access** — [Home Assistant](alerting/home-assistant.md), [Remote access](alerting/remote-access.md) ·
[Decisions](decisions.md)
