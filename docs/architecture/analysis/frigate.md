# Frigate

!!! info "Status: planned (M4)"

[Frigate](https://frigate.video) is the NVR.

- **Optional.** The system works without Frigate; it adds recording and an
  NVR UI. See [D-005](../decisions.md#d-005).
- **Input:** reads each camera from the [media gateway](../ingest/media-gateway.md)
  (`rtsp://<gateway>:8554/<camera_id>`), never from the camera directly.
- **Detection:** person detection using whichever detector suits the host —
  OpenVINO on Intel CPUs/iGPUs, a Coral TPU, an NVIDIA GPU, or plain CPU.
  A YOLO model exported for that detector is an option to evaluate later.
- **Recording:** continuous + event clips to local storage with retention
  limits. Prefer an SSD; size retention to the disk.
- **Home Assistant:** the Frigate integration exposes cameras, events and
  clips to the dashboard.

## Configuration files

`deploy/frigate/config.yml` is a template. Compose's one-shot
`frigate-config` service copies it to `data/frigate/config/` (git-ignored)
only if no config exists there; Frigate reads and writes that copy and keeps
its database beside it. The repo file is never modified by a running Frigate.

## Adding a camera

A new camera is a new entry in the camera catalog; the Frigate camera entry
is derived from it. Nothing else in the system depends on the camera model.

General camera advice: keep it on mains power, protect the stream with a
password, prefer wired or strong Wi-Fi, and rely on the
[heartbeat](ipcam-service.md#heartbeat) to report when it stops delivering
frames.
