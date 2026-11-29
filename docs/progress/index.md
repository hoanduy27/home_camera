# Progress

Current state of development. Updated with **every change** (see
[Changelog](changelog.md) for the dated history).

Legend: ✅ done · 🚧 in progress · ⏳ not started

## Milestones

| # | Milestone | Status | Exit criterion |
|---|---|---|---|
| M0 | Scaffolding: uv, strict ruff, pytest + coverage, Taskfile, betterleaks scan, Zensical docs, CLAUDE.md | ✅ | `task check` green |
| M1 | Core + alert path: registry, events (`ipcam.event/v1`), config, dispatcher, notifiers, `test-notify` | ✅ test alert received via ntfy (2026-11-29) | A test alert reaches a phone |
| M2 | Pipeline: gateways (MediaMTX), sources, camera workers, motion / first activity, inactivity, heartbeat, REST API (FastAPI + Swagger) | ⏳ | Live camera produces "they're up" and inactivity alerts |
| M3 | Fall detection: `FallAnalyzer`, pose backends, `replay` | ⏳ | Unit tests + staged-fall replays |
| M4 | Deployment: compose (MediaMTX, ipcam, HA, optional Frigate), host hardening, Tailscale + HA setup docs | 🚧 compose + image done | Running 24/7 on the server |
| M5 | HA side: actionable alerts, escalation, privacy mode, dashboard | ⏳ | Family onboarded |

## Open questions

- Strict type checker (basedpyright / mypy) alongside ruff?
- Confirm proposed decision [D-001](../architecture/decisions.md).
