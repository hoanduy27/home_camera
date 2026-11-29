# ipcam

Ambient home safety monitoring for an elderly household — camera-based fall
detection, inactivity alerts and daily activity notifications, built around
Frigate, Home Assistant and Tailscale. Analysis features are plugins; sources,
pose backends and notifiers are swappable via registries.

> **Not a medical device.** See [docs/caveats.md](docs/caveats.md).

## Quick start (development)

```sh
uv sync
task check   # or: uv run ruff check && uv run pytest
task docs:serve
```

See [docs/development.md](docs/development.md).
