# Plugins

!!! info "Status"
    **Built (M2):** motion detection, [`first_activity`](first-activity.md),
    [`inactivity`](inactivity.md). **Planned (M3):**
    [`fall_detection`](fall-detection.md).

Plugins are where analysis happens. Each plugin instance watches the frames of
one camera and emits events (`ipcam.event/v1`). Everything around them —
decoding, throttling, reconnecting, cooldowns, delivery — is done by the
[ipcam service](../analysis/ipcam-service.md#frame-flow).

## Plugin model

| Part | What it is |
|---|---|
| `Plugin.process(frame) -> list[Event]` | Called for every analysed frame (`analysis_fps`); returns zero or more events |
| `PluginContext` | First constructor argument: camera id and name, instance name, household timezone |
| Options | Explicit keyword arguments filled from the camera's `plugins:` config, so typos fail at startup |
| Registration | `@plugins.register("name")` in a module of `ipcam.plugins`, or the `ipcam.plugins` entry point for third-party packages |
| Isolation | A plugin that raises is logged and skipped; the camera and its other plugins keep running |

A camera can run one plugin several times under different instance names,
e.g. `quick-check: {type: inactivity, minutes: 5}`. Plugins stay **pure**:
they see frames and timestamps, never streams or notifiers, so they are
unit-tested with synthetic frames and injected clocks.

| Plugin | Events | Severity |
|---|---|---|
| [`first_activity`](first-activity.md) — "they're up" | `activity.first_of_day` | info |
| [`inactivity`](inactivity.md) | `inactivity.alert`, `inactivity.cleared` | warning, info |
| [`fall_detection`](fall-detection.md) (M3) | `fall.suspected`, `fall.confirmed`, `fall.recovered` | low, critical, info |

## Motion detection

Not a plugin itself: the camera worker runs the detector **once per frame**
and attaches the result (`frame.motion`, `frame.moving`) before any plugin
sees the frame, so motion-based plugins share one computation.

Each frame is downscaled (default width 320), converted to grey, blurred and
compared with a slowly adapting running-average background. The changed
fraction of pixels is `frame.motion`; at or above `min_area` (default 0.2 %)
the frame counts as `moving`. The background absorbs gradual light changes.
Plugins debounce further with *sustained motion*: movement must last a few
seconds, and still frames shorter than a gap tolerance (2 s) don't restart
the count.

!!! warning "Limits of pixel motion"
    Anything that changes pixels counts: a TV, a pet, curtains in a draught,
    and **the camera itself moving**. Such motion can keep `inactivity` from
    ever firing, or clear an alert with nobody there. In the M2 live test a
    camera nudge (view shifted ~20 px, exposure readjusted) changed 29 % of
    the pixels and sent a false "Movement again". No threshold separates that
    from a person: a shifted view changes more pixels than someone walking
    in. Pixel motion is therefore only a cheap trigger; presence will come
    from a person detector with tracking / optical flow
    ([D-014](../decisions.md#d-014)).
