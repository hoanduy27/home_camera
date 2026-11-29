# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## Project

`ipcam` — ambient home safety monitoring for an elderly household: camera-based
fall detection, inactivity alerts and "they're up" notifications, delivered to
family phones. Stack: Frigate (NVR + person detection) → **ipcam** (this repo,
Python analysis plugins + alert dispatch) → Home Assistant (accounts, push,
escalation) with Tailscale for remote access. Read
`docs/architecture/index.md` for the full picture and
`docs/progress/index.md` for what exists today.

This is safety-relevant software for real people. Prefer failing loudly over
failing silently; never weaken an alert path to make a test pass.

## Commands

```sh
uv sync                      # set up .venv (task itself is a dev dep: go-task-bin)
uv run task tools            # once: install betterleaks (needs Go)
uv run task fmt              # ruff format + ruff check --fix
uv run task lint             # ruff format --check + ruff check
uv run task test             # pytest + coverage (gate: 90 % branch)
uv run task secrets          # betterleaks credential-leak scan of committable files
uv run task docs:build       # zensical build — must succeed
uv run task check            # secrets + lint + test + docs: run before declaring done
uv run task gateway:test     # with the stack running: gateway/camera end-to-end check
```
Add dependencies with `uv add` / `uv add --group dev`; never edit `uv.lock` by
hand or use pip.

## Layout

- `src/ipcam/` — package (src layout): core modules (`registry`, `events`,
  `frames`, `config`, `dispatcher`, `pipeline`, `runtime`, `heartbeat`,
  `api`, `cli`) and one subpackage per component kind: `gateways/`,
  `sources/`, `detectors/`, `plugins/`, `notifiers/`. `sdk/` is the stable
  public API for components; `testing/` holds fakes and contract tests.
- `tests/` — pytest, mirrors the package structure.
- `docs/` — Zensical site (`zensical.toml`): `architecture/` grouped by
  layer (`ingest/`, `analysis/`, `plugins/`, `alerting/`, plus `index.md`
  overview and `decisions.md`), `progress/`, `deployment/` (guide and
  `example-setup.md`), `caveats.md`, `development.md`; custom JS/CSS in
  `docs/assets/` (registered via `extra_javascript`/`extra_css`). Any docs
  JS gets browser tests in `tests/e2e/` (marker `e2e`, `uv run task docs:e2e`).
- `Dockerfile`, `docker-compose.yml`, `deploy/` — container stack. Committed
  configs hold **no credentials**: secrets reach containers as env vars from
  `.env` (MediaMTX via `MTX_*`, Frigate via `FRIGATE_*`). Validate with
  `uv run task docker:config`.

## Code conventions

- Python ≥ 3.12, full type annotations, Google-style docstrings.
- Ruff runs with `select = ["ALL"]`. Fix the code rather than adding `noqa`;
  if a suppression is truly needed, use a specific code with a reason
  comment. Do not loosen `pyproject.toml` rules without asking.
- **No magic values.** Every number, string or bytes literal that carries
  meaning (limits, thresholds, units, sentinels) is a named module-level
  constant with a docstring. Enforced by ruff `PLR2004` (all value types)
  and flake8 `WPS432` (numbers anywhere); silencing either with `noqa` fails
  `task lint`. Keyword-argument defaults are fine — the parameter name is
  the name. Tests may use literal expected values.
- **Registry pattern:** gateways, sources, detectors, plugins and notifiers register
  via a decorator on the shared `Registry[T]`. Never maintain lists of
  built-ins: a registry auto-imports every non-`_` module of its `package`.
  Helpers that must not be imported that way go in `_private` modules.
  Third-party components register via entry points
  (`ipcam.gateways`, `ipcam.sources`, `ipcam.detectors`, `ipcam.plugins`,
  `ipcam.notifiers`). The core never names a component.
- **Detectors produce facts, plugins decide.** Detectors declare `provides`
  / `requires` annotation keys; plugins declare `requires`. Never add fields
  to `Frame` for a new fact: add an annotation key. Components import only
  from `ipcam.sdk` (built-ins may use their own subpackage's private helpers);
  changing `ipcam.sdk` needs a decision record (D-015).
- **Every component kind has contract tests** in `ipcam.testing`; a new
  component subclasses its contract in its test module.
  Constructors take explicit keyword arguments (no `**kwargs`) so config typos
  fail at startup.
- Keep detection logic **pure** (e.g. `FallAnalyzer` takes timestamps +
  tracks) so it is unit-testable without models or video. Model runtimes
  (OpenVINO, PyTorch) are optional extras imported inside their detector.
- Secrets only via `${ENV}` in YAML config, never committed. **Never log
  URLs or values containing tokens/passwords.** `task secrets` must pass;
  silence a genuine false positive by fingerprint in `.betterleaksignore`,
  never by disabling rules. Test fixtures use obviously fake values.
- **REST APIs are documented with OpenAPI/Swagger.** Any HTTP API ipcam
  exposes is built with FastAPI (typed request/response models), so the
  OpenAPI schema and Swagger UI (`/docs`) are generated from the code. Every
  endpoint has a summary, response models and error responses; tests assert
  the schema is served.
- Camera/stream credentials are separate fields (`username`, `password`),
  never embedded in URLs in config; code URL-encodes them when building
  stream URLs. Document new variables in `.env.example`.
- No heavy runtime deps on the server: PyTorch/`ultralytics` belong in an
  optional extra or dev group, not core dependencies (decision D-001).

## Testing

- Every behaviour change ships with unit tests; new code keeps the coverage
  gate green. Tests must be deterministic: inject clocks, no real network,
  no sleeping.
- Tests needing models or real video are marked `@pytest.mark.slow`.
- Warnings are errors (`filterwarnings = ["error"]`).

## Documentation rules (mandatory)

Docs are part of every change, not an afterthought. A change is not done until:

1. **Progress is updated.** Every change set adds a dated entry to
   `docs/progress/changelog.md` (newest first: what changed, why, which
   milestone). If it changes a milestone's status or resolves/opens a
   question, update the table and *Open questions* in
   `docs/progress/index.md`.
2. **Architecture reflects reality.** If a change adds, removes or alters a
   component, interface, data flow, config key or runtime dependency, update
   the matching page under `docs/architecture/` — the overview for anything
   cross-cutting, the deep-dive page in its layer folder for details. Each
   plugin has its own page under `docs/architecture/plugins/`. Update a page's
   `Status` admonition when its component moves from planned to built.
3. **Decisions are recorded.** A choice between alternatives (library,
   runtime, protocol, deployment) gets a new `D-NNN` entry in
   `docs/architecture/decisions.md`. Never rewrite a decided record;
   supersede it with a new one.
4. **New pages are in the nav** (`zensical.toml`) and `task docs:build`
   passes.

Architecture pages: overview = brief tech stack and how components work
together; deep dives = details for the curious (algorithms, thresholds,
interfaces).

**Stay hardware-agnostic.** The system must work with any video source (IP
camera, phone app, ONVIF device, …) and any Linux host. Docs describe roles
and requirements ("a camera that streams RTSP", "an Intel iGPU, if present"),
not specific models. Concrete devices (the J7 Prime phone, the Inspiron
laptop) appear **only** in `docs/deployment/example-setup.md`, as examples.
The same applies to code: no device-specific URLs, paths or assumptions
outside example configs.

## Git workflow

- Remote: `origin` = https://github.com/hoanduy27/home_camera (public).
- Commits and pushes go through the **`hoanduy27`** GitHub account (identity
  pinned in `.git/config`). Never use the `duyngtr` account; check
  `gh auth status` before any `gh` operation.
- **Never commit or push to `main`.** All work happens on a branch named
  `feat/…`, `fix/…`, `docs/…` or `chore/…`, and reaches `main` only through a
  pull request. The repo hooks (`uv run task hooks`) block commits on `main`
  and pushes to `main`; GitHub branch protection enforces the same remotely.
  Never bypass them (`--no-verify`, force-push).
- Every PR to `main` must pass CI (`.github/workflows/ci.yml`): credential
  scan (files + history), lint, unit tests on Python 3.12 and 3.13, docs
  build. Run `uv run task check` locally before pushing.
- Commit or open PRs only when asked. Never merge a PR yourself.
- One logical change per commit; conventional-style subjects
  (`feat(notifiers): …`, `docs: …`). Update Progress in the same PR.
