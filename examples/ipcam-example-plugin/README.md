# ipcam-example-plugin

A complete external ipcam component, kept in the ipcam repository so the
third-party path is tested in CI. It was created with

```sh
uv run ipcam new plugin night_wander --package examples/ipcam-example-plugin
```

and then filled in. It shows the parts every external package has:

- `pyproject.toml` declares the entry point
  (`[project.entry-points."ipcam.plugins"]`). That's how ipcam finds the
  plugin without anyone editing ipcam.
- `src/ipcam_example_plugin/night_wander.py` imports only from `ipcam.sdk`.
- `tests/test_night_wander.py` subclasses `PluginContract` from
  `ipcam.testing`, plus behaviour tests of its own.
- `docs/night-wander.md` describes the options.

Try it from the ipcam repository root:

```sh
uv run task example:test      # install into the dev venv, run its tests, check discovery
```
