# ipcam

Ambient home safety monitoring for an elderly household — camera-based fall
detection, inactivity alerts and daily activity notifications, built around
Frigate, Home Assistant and Tailscale. Analysis features are plugins; sources,
pose backends and notifiers are swappable via registries.

> **Not a medical device.** See [docs/caveats.md](docs/caveats.md).

## Quick start (development)

```sh
uv run task setup      # venv, betterleaks, git hooks (needs uv + Go)
uv run task check      # secrets + lint + tests + docs
uv run task docs:serve
```

`main` is protected: work on a `feat/…` branch and open a PR. See
[docs/development.md](docs/development.md).

## License

[Apache-2.0](LICENSE).
