# Plugins

!!! info "Status"
    **Built (M2):** [`first_activity`](first-activity.md),
    [`inactivity`](inactivity.md). **M2.5:** `requires`, public SDK helpers,
    contract tests (`requires` built; SDK and contract tests in progress).
    **Planned (M3):** [`fall_detection`](fall-detection.md).

Plugins are where analysis happens. Each plugin instance watches the frames of
one camera and emits events (`ipcam.event/v1`). Everything around them —
decoding, throttling, reconnecting, cooldowns, delivery — is done by the
[ipcam service](../analysis/ipcam-service.md#frame-flow).

## Plugin model

| Part | What it is |
|---|---|
| `Plugin.process(frame) -> list[Event]` | Called for every analysed frame (`analysis_fps`) after the detectors; returns zero or more events |
| `requires` | Class-level tuple of annotation keys the plugin reads, checked at startup; a frame on which a needed detector failed is not passed to `process` (M2.5) |
| `PluginContext` | First constructor argument: camera id and name, instance name, household timezone |
| Options | Explicit keyword arguments filled from the camera's `plugins:` config, so typos fail at startup |
| Registration | `@plugins.register("name")` in a module of `ipcam.plugins`, or the `ipcam.plugins` entry point for third-party packages ([Contributing](../../contributing/index.md)) |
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

## Signals plugins use

Plugins don't read pixels. They read [annotations](../detectors/index.md#annotations)
from [detectors](../detectors/index.md): `MOTION` today, `PEOPLE` and
`TRACKS` from M3. A plugin lists the keys it needs in `requires`, and the
runtime refuses to start a camera that doesn't configure detectors for them.

Debouncing and schedules come from the SDK (`ipcam.sdk`), so every plugin
uses the same tested helpers:

| Helper | Does |
|---|---|
| `SustainedSignal` | True once a boolean signal (e.g. "moving", "person present") has held for N seconds, tolerating short gaps. Today's private `SustainedMotion`, generalised. |
| `DailyWindow` | A local-time window like `05:00-12:00` or `always`, including windows across midnight |
