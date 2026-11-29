# `night_wander`

Emits `night_wander.detected` (info, with snapshot) when someone moves for at
least `min_motion_s` inside the night `window`, in household local time. It
reports once per run of movement and re-arms when the movement stops.

```yaml
cameras:
  hall:
    detectors:
      motion: {}
    plugins:
      night_wander: {window: "23:00-05:00", min_motion_s: 10}
```

| Option | Default | Meaning |
|---|---|---|
| `window` | `23:00-05:00` | Local-time window, may wrap midnight (`always` for all day) |
| `min_motion_s` | 10 | Seconds of sustained motion before the event |

Requires `MOTION` from ipcam's `motion` detector.
