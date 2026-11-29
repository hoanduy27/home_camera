# `inactivity`

!!! info "Status: built (M2)"

Counts idle seconds **only inside `active_hours`** (default `07:00-22:00`)
and emits `inactivity.alert` (warning) after `minutes` (default 30):

- the count **restarts at the start of each active period**, so sleeping
  through the night never causes a morning alert, but not getting up does;
- gaps without frames longer than `max_gap_s` (30 s) are not counted, since a
  dead camera is the heartbeat's job;
- the first sustained motion after an alert emits `inactivity.cleared` (info);
- optional `repeat_minutes` repeats the alert while inactivity continues.

```yaml
detectors:
  motion: {}
plugins:
  inactivity: {minutes: 30, active_hours: "07:00-22:00"}
```

Requires `MOTION` from the [`motion` detector](../detectors/motion.md), with its limits: a
camera nudge can send a false `inactivity.cleared`
([D-014](../decisions.md#d-014)).
