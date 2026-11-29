# Development

Requirements: [uv](https://docs.astral.sh/uv/) and, for the secrets scanner,
[Go](https://go.dev/dl/). [Task](https://taskfile.dev) is installed into the
virtualenv as a dev dependency (`go-task-bin`), so prefix it with `uv run`.

```sh
uv sync                      # create .venv from uv.lock (includes task)
uv run task setup            # once: sync + betterleaks + git hooks
uv run task tools            # install betterleaks (pinned) with go install
uv run task hooks            # enable .githooks (block main, scan on commit)
uv run task fmt              # ruff format + autofix
uv run task lint             # ruff (select = ALL) + flake8 WPS432 + no-magic-value escapes
uv run task test             # pytest with coverage (fails under 90 %)
uv run task secrets          # credential-leak scan of files git would commit
uv run task secrets:history  # credential-leak scan of every commit
uv run task gateway:test     # end-to-end test of the running MediaMTX gateway
uv run task docs:serve       # live docs preview
uv run task docs:e2e         # browser tests of the docs (Mermaid viewer)
uv run task example:test     # install examples/ipcam-example-plugin, run its tests, check discovery
uv run task check            # secrets + lint + test + docs build
```

## Credential-leak scanning

[betterleaks](https://github.com/betterleaks/betterleaks) scans tracked and
untracked-but-not-ignored files (`scripts/scan-secrets.sh`). Findings are
printed redacted and fail the task. For a confirmed false positive, add its
fingerprint to `.betterleaksignore` — never disable rules wholesale.

## Branches and pull requests

`main` is protected: never commit or push to it directly.

```sh
git switch main && git pull
git switch -c feat/<short-name>     # or fix/…, docs/…, chore/…
# … work, uv run task check, commit …
git push -u origin feat/<short-name>
gh pr create --base main
```

The git hooks refuse commits on `main` and pushes to `main`, and scan for
credentials on every commit. GitHub requires CI to pass before merging.

## Continuous integration

`.github/workflows/ci.yml` runs on every pull request (including PRs stacked on
other feature branches) and on pushes to `main` after merge:

| Job | What it checks |
|---|---|
| Credential scan | betterleaks over committable files **and** full git history |
| Lint | `ruff format --check`, `ruff check` |
| Unit tests | pytest with the 90 % coverage gate, Python 3.12 and 3.13 |
| Docs build | `zensical build`, then browser tests of the built site (Playwright + Chromium) |

## Configuration for local runs

```sh
cp .env.example .env               # fill in; .env is git-ignored
cp config.example.yaml config.yaml # git-ignored
set -a; . ./.env; set +a
uv run ipcam check-config         # also warns about secret-named variables under 12 characters
uv run ipcam test-notify
```

## Documentation diagrams

Mermaid diagrams get a viewer (`docs/assets/javascripts/mermaid-viewer.js`
and `docs/assets/stylesheets/mermaid-viewer.css`):

| Action | Mouse / keyboard | Touch |
|---|---|---|
| Pan | drag, arrow keys | drag (in fullscreen) |
| Zoom | toolbar, Ctrl/⌘ + scroll, `+` / `-` | pinch |
| Reset | toolbar, double-click, `0` | double-tap |
| Fullscreen | toolbar, `f`; `Esc` to leave | toolbar |

Plain scrolling keeps scrolling the page; it zooms only in fullscreen.
Zensical renders diagrams in a closed shadow root, so the viewer transforms
the whole diagram element rather than the SVG. Browser tests live in
`tests/e2e/` and run in CI after the docs build. Locally, install Chromium
once with `uv run playwright install chromium` (or set
`E2E_BROWSER_CHANNEL=chrome` to use an installed Chrome).

## No magic values

Meaningful literals (limits, thresholds, units, sentinels) must be named
module-level constants:

```python
MIN_TOKEN_LENGTH = 16
"""Shorter API tokens are rejected as guessable."""

if len(token) < MIN_TOKEN_LENGTH:
    ...
```

| Check | Catches |
|---|---|
| ruff `PLR2004` with `allow-magic-value-types = []` | numbers, strings and bytes in comparisons |
| flake8 + wemake `WPS432` (`.flake8`) | magic numbers anywhere (arithmetic, calls, defaults of `Field(...)`) |
| `task lint:no-magic-escapes` | any `noqa` that silences either rule |

Keyword-argument defaults such as `threshold: int = 25` are allowed (the
parameter names the value). Tests are exempt: literal expected values are
normal test style.
