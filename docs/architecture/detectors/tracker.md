# `tracker` — who is who across frames

!!! info "Status: built (M3)"

Requires `PEOPLE`, provides `TRACKS`: each person gets a `track_id` that stays
the same from frame to frame. Fall detection needs this to follow one
person's hip height over time, even when someone else walks through.

- **Algorithm:** two greedy stages, as in ByteTrack. Detections left
  unmatched by both start new tracks. It's pure NumPy, so it is unit-tested
  with synthetic boxes, needs no model and adds no dependency.
    1. **Box IoU** of at least `min_iou` (0.3). IoUs in the same 0.05 step
       count as a tie. Then the detection whose confident keypoints moved
       least (relative to the box diagonal) wins.
    2. **Body distance**, for what stage 1 left unmatched. The body point (hip
       midpoint, else box centre) may have moved at most `max_body_distance`
       (1.0) body lengths. A body length is the longer side of the track's
       box, the same whether upright or lying. Closest pairs go first.
       This stage exists for falls: a tall box becomes a wide one (IoU ~0.1
       on real detections) while the hips move less than one body length.
       With IoU alone the fall would start a new track already lying, and
       never be reported.
- **Missed detections don't end a track at once.** A track survives
  `max_missed_s` without a match (default a few seconds), because a fallen
  person is often partly hidden or detected poorly. `Track.last_seen` tells
  plugins how fresh it is.
- **New tracks are tentative** until matched in a second frame. A tentative
  track that misses its next frame is dropped at once (ByteTrack's
  unconfirmed tracks). Pose models sometimes emit a one-frame duplicate box
  for a person; otherwise it would live on for `max_missed_s` and could take
  the real person's next detection after a gap (seen live: a fall lost two
  frames to motion blur, and the duplicate took over the fallen person).
- Track ids are never reused within a run. `reset()` (after a reconnect)
  drops all tracks, and ids start again from 1.
- `/cameras` shows the number of live tracks.

```yaml
detectors:
  tracker: {max_missed_s: 5, min_iou: 0.3, max_body_distance: 1.0, keypoint_min_score: 0.3}
```

A stronger tracker (ByteTrack, or appearance features) can replace it
later as another detector providing `TRACKS`.
