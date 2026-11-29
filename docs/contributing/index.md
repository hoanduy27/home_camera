# Contributing a component

!!! info "Status: planned (M2.5)"
    The registries and entry points exist today (M1/M2). The SDK, the testing
    kit, `ipcam new` and the example package are built in M2.5
    ([D-015](../architecture/decisions.md#d-015)).

Everything in the [architecture](../architecture/index.md) that varies is a
**component**: one class in one module, registered by name. A contribution
never edits the core, never adds a name to a list, and never touches another
component.

| Kind | Registry / entry point | Base class | Layer | Built-ins |
|---|---|---|---|---|
| Gateway | `ipcam.gateways` | `MediaGateway` | [Ingest](../architecture/ingest/media-gateway.md) | `mediamtx`, `static` |
| Source | `ipcam.sources` | `FrameSource` | [Analysis](../architecture/analysis/ipcam-service.md) | `opencv` |
| Detector | `ipcam.detectors` | `Detector` | [Detectors](../architecture/detectors/index.md) | `motion`; M3: `yolo_pose`, `tracker` |
| Plugin | `ipcam.plugins` | `Plugin` | [Plugins](../architecture/plugins/index.md) | `first_activity`, `inactivity`; M3: `fall_detection` |
| Notifier | `ipcam.notifiers` | `Notifier` | [Alerting](../architecture/alerting/home-assistant.md) | `log`, `ntfy`, `homeassistant`, `telegram` |

`ipcam plugins` (and `GET /plugins`) lists every registry and what's in it.
That list is generated from the registries; neither the code nor the docs
keep one by hand.

## The toolkit

| Piece | What it gives you |
|---|---|
| **`ipcam.sdk`** | The stable public surface: base classes, contexts, registries, `Frame`, `Event`, `Severity`, annotation keys and types, `SustainedSignal`, `DailyWindow`. Import only from here; everything else in `ipcam` is internal and may change. |
| **`ipcam.testing`** | Fakes (`make_frame`, `FakeClock`, `RecordingNotifier`, scripted sources) and **contract tests**: subclass `PluginContract`, `DetectorContract`, `NotifierContract`, `SourceContract` or `GatewayContract`, point it at your class, and pytest checks the rules every component of that kind must follow. |
| **`ipcam new <kind> <name>`** | Scaffolds the module, its contract test and a docs page from templates. Kinds come from the registries, and `--package <dir>` targets an external package instead of this repo. |
| **`examples/ipcam-example-plugin/`** | A complete external package (`pyproject.toml` with an entry point, plugin, contract test). CI installs it and checks it's discovered, so the third-party path can't rot. |

## Two ways to contribute

**In this repo (built-in).** Run `ipcam new plugin <name>`, fill in the
module, then `uv run task check`. The new module is found by the registry's
package scan. Add the docs page to the nav and a Progress entry, as
[CLAUDE.md](https://github.com/hoanduy27/home_camera/blob/main/CLAUDE.md)
requires.

**As your own package.** Depend on `ipcam`, import from `ipcam.sdk`, and
declare an entry point:

```toml
[project.entry-points."ipcam.plugins"]
night_wander = "ipcam_night_wander:NightWander"
```

Install it into the ipcam image or environment. It loads lazily on first use,
and `ipcam plugins` shows it.

## Rules every component follows

These are what the contract tests check:

- **Explicit keyword options**, no `**kwargs`, so config typos fail at
  startup. Validate values in `__init__` and raise `ValueError` with the
  option's name.
- **Declare what you read and produce.** Detectors declare `provides` and
  `requires`; plugins declare `requires`. The runtime checks the wiring
  before any frame flows.
- **Pure and deterministic.** Time comes from the frame (`frame.time`,
  `frame.monotonic`), never from the clock. Clips replay identically.
- **No secrets in logs or errors.** Credentials arrive as options from
  `${ENV}`; never log URLs that contain them.
- **No magic values** ([D-013](../architecture/decisions.md#d-013)), full
  type annotations, Google-style docstrings.
- **Heavy dependencies are optional extras**, imported inside the module
  that needs them, never at core import time.
