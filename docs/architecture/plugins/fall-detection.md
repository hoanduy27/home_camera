# Fall detection

!!! info "Status: built (M3)"
    The analyser and plugin are built, unit-tested on synthetic tracks, and
    regression-tested on both pose models' detections of a live staged-fall
    session (falls sideways, toward the camera, half hidden by a chair, and
    look-alikes). Thresholds are set across that whole clip set (Progress).

!!! warning
    Video fall detection is a supplement, not a medical device. It misses
    some falls and raises false alarms. See [Safety caveats](../../caveats.md).

## Inputs

`fall_detection` **requires `TRACKS`**, so a camera that enables it also
configures a [pose detector](../detectors/pose.md) (`rtmo_pose` or
`yolo_pose`) and the [`tracker`](../detectors/tracker.md). The plugin itself contains
no model code; it's a thin wrapper around the pure `FallAnalyzer`.

```yaml
detectors:
  people: {type: yolo_pose, model: /models/yolo11n-pose_openvino_model}
  tracker: {}
plugins:
  fall_detection: {confirm_s: 10}
```

## Heuristic (`FallAnalyzer`)

A pure class fed `(timestamp, tracks, frame size)`, one state machine per
`track_id`. It needs no model or video to test. The state machine asks a
**scorer** three questions about each track's recent observations: is the
person *collapsing*, *lying*, *upright*? The built-in `HeuristicScorer`
answers from boxes and keypoints. A learned skeleton-sequence classifier
can replace it behind the same `FallScorer` interface (`history_s` plus
`evidence(observations) -> Evidence`) without touching the state machine.

```mermaid
stateDiagram-v2
    [*] --> Upright
    Upright --> Suspected: collapse ending lying<br/>or collapse, then vanished in place
    Suspected --> Confirmed: still down after N s
    Suspected --> Upright: upright again
    Confirmed --> Recovered: upright again
    Recovered --> Upright
```

### Cues

All cues are fractions of the person's **scale `H`**: their tallest upright
box in the last `height_window_s` (10 s). They hold at any camera angle or
distance. A raised camera looking down at a room is the hard case: there,
a falling person's hips travel only 0.2–0.3 H in the image, while the box
collapses to about a third of its height.

- **Collapse**: the mean of the drops within `drop_window_s` (2 s):
    - the box height shrinking,
    - the box's top edge (the head) dropping,
    - the hips dropping (left out when they aren't visible).

  It counts from `drop_fraction` (0.3). No single drop decides. The window
  covers a fall's descent plus the frames a detector loses to motion blur
  during it (one or two at 2 fps on the live clips).
- **Lying**: at least `min_lying_cues` (2) of:
    - the torso at least `lying_angle_deg` (60°) from vertical,
    - a box wider than tall,
    - the head at or below hip level,
    - a box at most `lying_height` (0.5) × H tall.

  A fall toward or away from the camera keeps the 2D torso near vertical
  (7–43° live) while the box is wide and low. That's why the angle alone
  never decides, and neither does a wide box: a duplicate box can be wide.
- **Upright**: the torso within `upright_angle_deg` (30°) of vertical, in a
  box taller than wide.

### Transitions

- **Suspected** when one observation shows both a collapse and a lying
  posture: **standing to lying within the drop window**. Getting down in two
  steps (kneeling or sitting on the floor fast, lying down seconds later) is
  a collapse without lying, followed by lying without a collapse. That's the
  difference between the live slow lie-down and a fall toward the camera,
  whose end postures are the same.
- **Suspected** also when a track was **collapsing at its last observation
  and then is unseen for `vanish_s` (3 s)**, in place: its last box isn't at
  the frame edge (that's walking out of view), and no track already known
  before it vanished is on its spot (that's a duplicate box or a bystander).
  A track that appears there only afterwards may be the fallen person
  re-detected, so it doesn't count. The suspicion dates from the collapse.
- **Confirmed** once `confirm_s` (10 s) have passed since the suspicion
  without recovering.
- **Recovered / cleared**: upright again, `recover_s` (3 s) after first
  standing up, upright at that moment, and **never lying in between**.
  Leaning forward while getting up doesn't restart the clock; lying down
  again does. After a suspicion this clears it quietly; after a confirmed
  fall it sends `fall.recovered`.
- **Missing detections while down do not reset the timer.** A fallen person
  is often partly occluded or poorly detected. The timer runs whether the
  track is missing (`matched: false`) or gone from the tracker altogether.

| Situation | Outcome | Why |
|---|---|---|
| Sitting or crouching down quickly | no event | box height kept, or not lying |
| Getting down in two steps (kneel or sit on the floor, then lie) | no event | the collapse and the lying posture are seconds apart |
| Picking something up from the floor | no event | the drop is small (≤ 0.25 H live) |
| **Lying down in one quick movement** (onto a sofa, a floor-level bed, a mattress) | **false alarm** (known) | standing to lying in under 2 s is a fall in every signal used; furniture height isn't measurable from a raised camera |
| Someone first seen already lying | no event | no upright height to measure a collapse against |
| Walking out of view | no event | the box vanished at the frame edge |
| Two people, one falls | events only for the faller's `track_id` | one state machine per track |

### Known limits

- **A fallen person who sits up on the floor counts as upright.** After a
  quick fall where they sit up within `recover_s`, the suspicion clears
  quietly (the live clip `b`: suspected, never confirmed).
- **A person lost for longer than the tracker's `max_missed_s`** comes back
  as a new track. A confirmed fall then gets no `fall.recovered` (the safe
  direction), and the new track's later falls are judged afresh.
- **The detector matters.** On the live clips, YOLO-pose lost a
  half-hidden fallen person for ~28 s and ~40 s, where RTMO kept them in
  every frame. The first fall still confirmed, but YOLO never saw them up
  again under the same track, so it missed the second fall.

```yaml
plugins:
  fall_detection:
    confirm_s: 10          # down this long -> fall.confirmed (critical)
    recover_s: 3           # upright this long -> recovered / suspicion cleared
    vanish_s: 3            # collapsing, then unseen this long in place -> suspected
    drop_fraction: 0.3     # collapse score, as a fraction of upright height H
    drop_window_s: 2
    lying_angle_deg: 60
    upright_angle_deg: 30
    lying_aspect: 1.0      # wider than this x height is a lying cue
    lying_height: 0.5      # at most this x H tall is a lying cue
    min_lying_cues: 2
```
- Events: `fall.suspected` (warning), `fall.confirmed` (critical),
  `fall.recovered` (info). Each carries the `track_id`, and the snapshot of the
  frame that triggered it.

### Measured on the live session

Tracker → `FallAnalyzer` on both models' detections (2 fps). Each "fall"
counts as one `fall.confirmed`.

| Clip | What | `rtmo_pose` | `yolo_pose` |
|---|---|---|---|
| a3 | fall toward the camera | confirmed | confirmed |
| b | quick fall, up within ~5 s | suspected only | suspected only |
| aside | two sideways falls, #1 half hidden | both confirmed | #1 confirmed, #2 missed (person lost) |
| f | walk in, fall | confirmed | confirmed |
| cde | sit fast, lie down slowly, pick up | no events | no events |

The collapse score at the observation where lying starts was 0.33–0.43 on
every fall. On the look-alikes, it was at most 0.25 wherever the posture
was lying: 0.25 for `yolo_pose` and 0.14 for `rtmo_pose`, against a
`drop_fraction` of 0.3. The regression fixtures (boxes and keypoints only)
are `tests/fixtures/pose-live-*.json`.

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
