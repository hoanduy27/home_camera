# `tracker` — who is who across frames

!!! info "Status: built (M3)"

Requires `PEOPLE`, provides `TRACKS`: each person gets a `track_id` that stays
the same from frame to frame. Fall detection needs this to follow one
person's hip height over time, even when someone else walks through.

- **Algorithm:** greedy association on box IoU, with keypoint distance as
  the tie-breaker. IoUs in the same 0.05 step count as a tie. Then the
  detection whose confident keypoints moved least (relative to the box
  diagonal) wins. A pair needs at least `min_iou` overlap, and unmatched
  detections start new tracks. It's pure NumPy, so it is unit-tested with
  synthetic boxes, needs no model and adds no dependency.
- **Missed detections don't end a track at once.** A track survives
  `max_missed_s` without a match (default a few seconds), because a fallen
  person is often partly hidden or detected poorly. `Track.last_seen` tells
  plugins how fresh it is.
- Track ids are never reused within a run. `reset()` (after a reconnect)
  drops all tracks, and ids start again from 1.
- `/cameras` shows the number of live tracks.

```yaml
detectors:
  tracker: {max_missed_s: 5, min_iou: 0.3, keypoint_min_score: 0.3}
```

A stronger tracker (ByteTrack, or appearance features) can replace it
later as another detector providing `TRACKS`.
