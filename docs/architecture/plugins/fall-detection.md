# Fall detection

!!! info "Status: planned (M3)"

!!! warning
    Video fall detection is a supplement, not a medical device. It misses
    some falls and raises false alarms. See [Safety caveats](../../caveats.md).

## Inputs

`fall_detection` **requires `TRACKS`**, so a camera that enables it also
configures the [`yolo_pose`](../detectors/pose.md) and
[`tracker`](../detectors/tracker.md) detectors. The plugin itself contains
no model code; it's a thin wrapper around the pure `FallAnalyzer`.

```yaml
detectors:
  people: {type: yolo_pose, model: /models/yolo11n-pose_openvino_model}
  tracker: {}
plugins:
  fall_detection: {confirm_s: 10}
```

## Heuristic (`FallAnalyzer`)

A pure class fed `(timestamp, tracks)`, one state machine per `track_id`. It
needs no model or video to test.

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
- Events: `fall.suspected` (warning), `fall.confirmed` (critical),
  `fall.recovered` (info). Each carries the `track_id`, and the snapshot of the
  frame that triggered it.

## Evaluation

`ipcam replay <clip> --camera <id>` runs the camera's full pipeline
(detectors and plugins from `config.yaml`) on a recorded file, using
media-time timestamps. It prints the events as JSON lines and delivers
nothing unless `--notify` is given.

With `--expect <labels.yaml>` it compares the events against labelled
times and reports hits, misses and false alarms. Clips are staged falls
plus normal activity that looks similar (sitting down quickly, lying on a
sofa, picking something up). They're recorded on the real camera and
kept **out of the repo**, since they show the inside of the home. Results
are recorded in Progress. Thresholds come from these measurements across the
whole clip set, never from fitting one clip
([D-014](../decisions.md#d-014)).
