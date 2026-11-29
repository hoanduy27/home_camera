# `first_activity` — "they're up"

!!! info "Status: built (M2)"

Emits `activity.first_of_day` (info, with snapshot) on the first sustained
motion (`min_motion_s`, default 5 s) inside `window` (default
`05:00-12:00`), once per local day. Motion outside the window, such as a
night-time trip to the kitchen, is ignored.

```yaml
detectors:
  motion: {}
plugins:
  first_activity: {window: "05:00-12:00", min_motion_s: 5}
```

Requires `MOTION` from the [`motion` detector](../detectors/motion.md), with its limits.
