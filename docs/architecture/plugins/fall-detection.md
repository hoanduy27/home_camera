# Fall detection

!!! info "Status: built (M3)"
    The analyser and plugin are built and unit-tested on synthetic tracks.
    Thresholds are starting points until staged falls and normal-activity
    clips have been replayed and scored (Progress).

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

- **Hip drop.** The mean height of the confident hip keypoints falls by
  `drop_fraction` (0.3) of the person's tallest upright box in the last
  `height_window_s` (10 s), within `drop_window_s` (1.5 s).
- **Lying posture**, within `posture_window_s` (3 s) of the drop. The torso
  (hips to shoulders) is at least `lying_angle_deg` (60°) from vertical. If
  the shoulders aren't visible, the box is wider than tall instead.
- **Upright**: torso within `upright_angle_deg` (30°) of vertical, in a box
  taller than wide. Upright for `recover_s` (3 s) ends a suspicion quietly,
  or a confirmed fall with `fall.recovered`.
- **Confirmed** once `confirm_s` (10 s) have passed since the suspicion
  without recovering.
- **Missing detections while down do not reset the timer.** A fallen person
  is often partly occluded or poorly detected. The timer runs whether the
  track is missing (`matched: false`) or gone from the tracker altogether.

| Situation | Outcome | Why |
|---|---|---|
| Sitting or crouching down quickly | no event | the hips drop, but the torso stays upright |
| Lying down slowly (on a sofa or bed) | no event | the hips never drop fast enough |
| Dropping quickly onto a raised sofa | no event when the hips drop less than `drop_fraction` |
| **Dropping quickly onto a floor-level bed or mattress** | **false alarm** (known) | it looks like a fall in every signal used |
| Someone first seen already lying | no event | no upright height to measure a drop against |
| Two people, one falls | events only for the faller's `track_id` | one state machine per track |

```yaml
plugins:
  fall_detection:
    confirm_s: 10          # down this long -> fall.confirmed (critical)
    recover_s: 3           # upright this long -> recovered / suspicion cleared
    drop_fraction: 0.3     # hip drop, as a fraction of upright height
    drop_window_s: 1.5
    posture_window_s: 3
    lying_angle_deg: 60
    upright_angle_deg: 30
```
- Events: `fall.suspected` (warning), `fall.confirmed` (critical),
  `fall.recovered` (info). Each carries the `track_id`, and the snapshot of the
  frame that triggered it.

## Evaluation

`ipcam replay <clip>... --camera <id>` runs the camera's full pipeline
(detectors and plugins from `config.yaml`) on recorded files, a fresh
pipeline per clip, using media-time timestamps. It prints the events as JSON
lines (with `offset_s` into the clip), then each detector's `ms mean` /
`ms p95` over the clip. Nothing is delivered unless `--notify` is given.

With `--expect <labels.yaml>` it scores the events against labelled times
and prints a per-clip and total table: hits, misses, false alarms and mean
detection delay. `--json` prints everything as one document, for comparing
models.

```yaml
version: 1
tolerance_s: 5               # a label is hit by an event within +- 5 s
types: [fall.confirmed]      # scored event types (default: every labelled type)
clips:
  fall-01.mp4:               # by file name
    - {type: fall.confirmed, at: 14.0}
    - {type: fall.confirmed, at: 61.5, tolerance_s: 8}
  sofa-01.mp4: []            # normal activity: every scored event is a false alarm
```

Each label is hit by the first unmatched event of its type within its
window. The delay is the event's time minus the label's. Unmatched labels
are misses, and unmatched scored events are false alarms. A clip missing from
the labels is an error, so nothing goes unscored by accident. Clips are staged falls
plus normal activity that looks similar (sitting down quickly, lying on a
sofa, picking something up). They're recorded on the real camera and
kept **out of the repo**, since they show the inside of the home. Results
are recorded in Progress. Thresholds come from these measurements across the
whole clip set, never from fitting one clip
([D-014](../decisions.md#d-014)).
