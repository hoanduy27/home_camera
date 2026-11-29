# Fall detection

!!! info "Status: planned (M3)"

!!! warning
    Video fall detection is a supplement, not a medical device. It misses
    some falls and raises false alarms. See [Safety caveats](../../caveats.md).

## Pose estimation

The model is **YOLO-pose** (e.g. `yolo11n-pose`): per-person bounding box plus
17 COCO keypoints. It sits behind a pose-backend registry so it can be swapped
(e.g. for RTMPose).

| Backend | Runtime | Use |
|---|---|---|
| `yolo_openvino` | OpenVINO IR on Intel CPU / iGPU, ~100 MB, no PyTorch | Production on Intel hosts |
| `yolo_ultralytics` | `ultralytics` + PyTorch (CPU or CUDA), GBs on disk | Development, export, `replay`, NVIDIA hosts |

Other runtimes (e.g. ONNX Runtime) can be added as further backends without
touching the plugin. The model is exported once on a dev machine
(`yolo export model=yolo11n-pose.pt format=openvino`) and the IR is copied to
the server. See [decision D-001](../decisions.md#d-001).

## Heuristic (`FallAnalyzer`)

A pure class fed `(timestamp, list[Person])`; no model or video needed to test.

```mermaid
stateDiagram-v2
    [*] --> Upright
    Upright --> Suspected: sudden hip drop<br/>+ horizontal torso / wide bbox
    Suspected --> Confirmed: still down after N s
    Suspected --> Upright: upright again
    Confirmed --> Recovered: upright again
    Recovered --> Upright
```

- **Hip drop** — hip height falls by more than a fraction of the person's
  recent upright body height within a short window.
- **Lying posture** — torso angle near horizontal and/or bbox wider than tall.
- **Missing detections while down do not reset the timer** — a fallen person
  is often partly occluded or poorly detected.
- Events: `fall.suspected` (low severity), `fall.confirmed` (critical),
  `fall.recovered` (info).

## Evaluation

`ipcam replay <clip>` runs the full pipeline on a recorded file with media-time
timestamps, so staged falls (and normal activity such as sitting down or
picking something up) can be used to tune thresholds and count false alarms.
