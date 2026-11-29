# Contributing a component

!!! info "Status: built (M2.5)"
    Registries and entry points (M1/M2); `ipcam.sdk`, the `ipcam.testing`
    kit, `ipcam new` and the example package (M2.5,
    [D-015](../architecture/decisions.md#d-015)).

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
| **`ipcam.testing`** | Fakes (`make_frame`, `FakeClock`, `RecordingNotifier`, `ScriptedSource`) and **contract tests**: subclass `PluginContract`, `DetectorContract`, `NotifierContract`, `SourceContract` or `GatewayContract`, point it at your class, and pytest checks the rules every component of that kind must follow. Needs pytest (`ipcam[testing]`). |
| **`ipcam new <kind> <name>`** | Scaffolds a working module, its contract test and a docs page from templates. Kinds come from the registries (`gateway`, `source`, `detector`, `plugin`, `notifier`), and `--package <dir>` targets an external package instead of this repo. Never overwrites a file. |
| **`examples/ipcam-example-plugin/`** | A complete external package (`night_wander`), created with `ipcam new … --package` and filled in: `pyproject.toml` with its entry point and a strict ruff config, the plugin, a contract test and behaviour tests. CI (`task example:test`) installs it, runs its tests and checks ipcam discovers it, so the third-party path can't rot. |

## Two ways to contribute

**In this repo (built-in).** Run `uv run ipcam new plugin <name>`, fill in the
module, then `uv run task check`. The new module is found by the registry's
package scan. Add the docs page to the nav and a Progress entry, as
[CLAUDE.md](https://github.com/hoanduy27/home_camera/blob/main/CLAUDE.md)
requires.

| Kind | Module | Test | Docs page |
|---|---|---|---|
| any | `src/ipcam/<kind>s/<name>.py` | `tests/test_<kind>_<name>.py` | the kind's folder under `docs/architecture/` |

**As your own package.** `ipcam new plugin <name> --package <dir>` creates
`<dir>/src/<pkg>/<name>.py`, `<dir>/tests/test_<name>.py`,
`<dir>/docs/<name>.md` and, for a new package, a `pyproject.toml` with
the entry point (for an existing one it prints the lines to add). `<pkg>`
is the folder name with `-` as `_`. Depend on `ipcam`, import from
`ipcam.sdk`, and declare an entry point:

```toml
[project.entry-points."ipcam.plugins"]
night_wander = "ipcam_night_wander:NightWander"
```

Install it into the ipcam image or environment. It loads lazily on first use,
and `ipcam plugins` shows it.

## A contract test

```python
from ipcam.testing import PluginContract, make_frame
from ipcam.sdk.annotations import MOTION, Motion

from ipcam_night_wander import NightWander


class TestNightWander(PluginContract):
    component = NightWander
    name = "night_wander"  # the registered name
    invalid_options = ({"window": "nope"},)  # each must raise ValueError naming the option

    def options(self):  # valid constructor options
        return {"window": "22:00-06:00"}

    def frames(self):  # optional: realistic inputs (default: sample annotations)
        return [make_frame(s, annotations={MOTION: Motion(1.0, moving=True)}) for s in range(10)]
```

| Contract | Checks (besides registration, keyword-only options, unknown and invalid options) |
|---|---|
| `PluginContract` | `requires` is a tuple of keys; `process` returns a list of events for its camera, instance and frame time; the same frames replay to the same events |
| `DetectorContract` | `provides` (non-empty) and `requires` are disjoint tuples of keys; `detect` returns exactly `provides` with the right types; the frame image is untouched; `status()` is JSON; after `reset()` it behaves like a new detector |
| `NotifierContract` | every severity sends, with and without snapshot; `close()` twice is safe; with `failing()` overridden, failures raise `NotificationError` without URLs or secret option values |
| `SourceContract` | frames are uint8 BGR of the right camera, unannotated and in order; a finite source ends with `SourceError`; `close()` twice is safe |
| `GatewayContract` | stream URLs differ per camera; `is_ready` is `True`, `False` or `None`; `close()` twice is safe |

HTTP components take a `client` option so tests pass an `httpx.Client` with
a mock transport. Contract tests never touch the network. Webhook-style
notifiers can subclass `ipcam.sdk.HttpNotifier`: it owns the client and turns
HTTP failures into `NotificationError` without the URL.

To register a test-only component (a probe or a broken double), use
`ipcam.testing.registered(registry, name, cls)` as a context manager. It
unregisters on exit (`Registry.unregister`), so listings stay clean.

## Rules every component follows

These are what the contract tests check (the secrets rule can only be
reviewed):

- **Explicit keyword options**, no `**kwargs`, so config typos fail at
  startup. Validate values in `__init__` and raise `ValueError` with the
  option's name.
- **Declare what you read and produce.** Detectors declare `provides` and
  `requires`; plugins declare `requires`. The runtime checks the wiring
  before any frame flows.
- **Pure and deterministic.** Time comes from the frame (`frame.time`,
  `frame.monotonic`), never from the clock. Clips replay identically.
- **No secrets in logs or errors.** Credentials arrive as options from
  `${ENV}`; never log URLs that contain them. **Exception messages too:** a
  detector's or plugin's error appears in `/cameras` and is sent to the
  heartbeat service. ipcam masks values it knows came from `${ENV}` and
  URL logins, but that is a safety net, not permission.
- **No magic values** ([D-013](../architecture/decisions.md#d-013)), full
  type annotations, Google-style docstrings.
- **Heavy dependencies are optional extras**, imported inside the module
  that needs them, never at core import time.
