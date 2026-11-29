# Detectors

!!! info "Status"
    **Built (M2.5):** the detector stage, typed annotations on an immutable
    `Frame`, startup wiring checks, and `motion` as the first detector
    ([D-015](../decisions.md#d-015)), imported from `ipcam.sdk`; contract
    tests in `ipcam.testing`. **Built (M3):** the pose detectors
    (`yolo_pose`, `yolo_pose_ultralytics`, `rtmo_pose`) and `tracker`, with
    per-detector timing. **Not yet chosen:** the default pose model, decided by
    measurement on replays and live.

Detectors turn pixels into **facts about the frame**: how much changed, where
people are, their keypoints, which person is which across frames, how things
move. They don't decide anything. [Plugins](../plugins/index.md) read those
facts and decide when to alert.

```mermaid
flowchart LR
    src["Source<br/>(frame)"] --> d1["motion"] --> d2["yolo_pose"] --> d3["tracker"] --> p["Plugins"]
    d1 -. "MOTION" .-> p
    d2 -. "PEOPLE (boxes + keypoints)" .-> d3
    d3 -. "TRACKS" .-> p
```

## Why a separate stage

- **Shared work.** A person detector is expensive. When several plugins
  need people, it runs once per frame, not once per plugin.
- **Swappable facts.** `inactivity` needs "is someone there and moving".
  That fact can come from pixel motion today, and later from person tracks or
  optical flow ([D-014](../decisions.md#d-014)), without changing the plugin.
- **Nothing hardcoded.** The core knows no detector by name. Detectors
  register like every other component, and the facts they produce are typed
  keys from the SDK, not fixed fields on `Frame`.

## Annotations

A detector returns **annotations**: values stored on the frame under typed
keys. The frame is immutable; the stage returns a new frame with the
annotations added.

```python
from ipcam.sdk import Key, annotations as ann

value: ann.Motion = frame[ann.MOTION]  # typed: Key[Motion]
people = frame.get(ann.PEOPLE, ())  # optional read with a default
```

- `Key[T]` holds a name and a type. Two keys with the same name are an
  error at import time, so a third-party package can't silently shadow a
  built-in fact.
- **Standard vocabulary** in `ipcam.sdk.annotations` (frozen dataclasses,
  NumPy arrays where it matters):

| Key | Type | Produced by |
|---|---|---|
| `MOTION` | `Motion(ratio, moving, mask_bbox)` | `motion` |
| `PEOPLE` | `tuple[Person, ...]`: `box` (x1, y1, x2, y2), `score`, `keypoints` (17 × 2, read-only) and `keypoint_scores`, indexed by `Keypoint` (COCO-17) | `yolo_pose`, `yolo_pose_ultralytics`, `rtmo_pose` |
| `TRACKS` | `tuple[Track, ...]`: `track_id`, latest `person`, `first_seen`, `last_seen`, `matched` (false while missing) | `tracker` |
| `FLOW` | `Flow(magnitude, global_shift)` | optical flow (after M3) |

Contributors may define new keys in their own packages; the vocabulary is
not a closed list.

## Detector contract

```python
from ipcam.sdk import Detector, DetectorContext, Frame, annotations as ann, detectors


@detectors.register("motion")
class MotionDetector(Detector):
    provides = (ann.MOTION,)
    requires = ()

    def __init__(
        self,
        context: DetectorContext,
        *,
        threshold: int = 25,
        min_area: float = 0.002,
        width: int = 320,
    ) -> None: ...

    def detect(self, frame: Frame) -> dict[Key, object]:
        return {ann.MOTION: ann.Motion(...)}

    def reset(self) -> None:  # called after a reconnect: forget history
        ...
```

| Part | Rule |
|---|---|
| `provides` / `requires` | Class-level tuples of keys. The runtime orders a camera's detectors so every `requires` is provided earlier, and rejects cycles or gaps at startup. |
| `detect(frame)` | Returns exactly the keys in `provides`. A missing or extra key is a bug reported by the stage and caught by the contract tests. |
| Options | Explicit keyword arguments filled from config, as for every component. |
| `reset()` | Clears internal state after a stream reconnect (backgrounds, tracks). |
| `status()` | Optional: a small JSON-serialisable dict shown per instance in `/cameras` (e.g. `motion`: `ratio`, `moving`, `last_moving`). Called after every frame, so keep it cheap. |
| Cost | The stage times every `detect` call; `/cameras` adds `ms_mean` and `ms_p95` over the last 100 analysed frames to each detector's entry, and `ipcam replay` prints them for whole clips. |
| Failure | A detector that raises (or returns other keys or types than it declared) is logged once per distinct error. Its keys are absent for that frame, so detectors and plugins that require them skip the frame, and the camera keeps running. While it keeps failing, `/cameras` shows `last_error: "detector <name>: <error>"`; the first healthy frame clears it and logs a recovery. If any detector or plugin fails on every analysed frame for longer than `heartbeat.max_frame_age_s`, the heartbeat reports `/fail` and `/health` is `degraded`, because the camera's alerts can no longer fire. |
| Purity | Heavy runtimes (OpenVINO, PyTorch) are imported **inside** the detector module, never by the core, and live in optional extras. |

## Configuration

Each camera lists its detectors by instance name, like plugins. Order in
the file doesn't matter, because the runtime sorts by `requires`.

```yaml
cameras:
  livingroom:
    detectors:
      motion: {threshold: 25, min_area: 0.002}
      people: {type: yolo_pose, model: /models/yolo11n-pose_openvino, device: AUTO}
      tracker: {}
    plugins:
      inactivity: {minutes: 30}
      fall_detection: {}
```

**Every plugin declares the keys it needs** (`requires`). If a camera enables
a plugin whose keys no configured detector provides, startup fails with a
message naming the missing key and the detectors that provide it. Nothing is
added implicitly.

Startup also fails, naming the camera, when a detector provides nothing,
two detectors provide the same key, a detector requires a key nobody
provides, or detectors require each other (a cycle). Independent detectors
run in the order they're configured.

The camera-level `motion:` key of M2 is rejected with a message showing
how to move its options under `detectors:` (pre-release, so there is no
silent fallback).

## Built-in detectors

| Detector | Provides | Requires | Milestone | Page |
|---|---|---|---|---|
| `motion` | `MOTION` | — | M2.5 (moved from the core) | [Motion](motion.md) |
| `yolo_pose`, `yolo_pose_ultralytics`, `rtmo_pose` | `PEOPLE` | — | M3 | [Pose](pose.md) |
| `tracker` | `TRACKS` | `PEOPLE` | M3 | [Tracker](tracker.md) |
| optical flow | `FLOW` | — | after M3 (D-014) | — |

Third-party detectors register through the `ipcam.detectors` entry point;
see [Contributing](../../contributing/index.md).
