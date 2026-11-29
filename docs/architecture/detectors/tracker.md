# `tracker` — who is who across frames

!!! info "Status: planned (M3)"

Requires `PEOPLE`, provides `TRACKS`: each person gets a `track_id` that stays
the same from frame to frame. Fall detection needs this to follow one
person's hip height over time, even when someone else walks through.

- **Algorithm:** greedy association on box IoU, with keypoint distance as
  the tie-breaker. It's pure NumPy, so it is unit-tested with synthetic
  boxes, needs no model and adds no dependency.
- **Missed detections don't end a track at once.** A track survives
  `max_missed_s` without a match (default a few seconds), because a fallen
  person is often partly hidden or detected poorly. `Track.last_seen` tells
  plugins how fresh it is.
- `reset()` (after a reconnect) drops all tracks.

```yaml
detectors:
  tracker: {max_missed_s: 5, min_iou: 0.3}
```

A stronger tracker (ByteTrack, or appearance features) can replace it
later as another detector providing `TRACKS`.
