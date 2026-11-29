# Progress

Current state of development. Updated with **every change** (see
[Changelog](changelog.md) for the dated history).

Legend: ✅ done · 🚧 in progress · ⏳ not started

## Milestones

| # | Milestone | Status | Exit criterion |
|---|---|---|---|
| M0 | Scaffolding: uv, strict ruff, pytest + coverage, Taskfile, betterleaks scan, Zensical docs, CLAUDE.md | ✅ | `task check` green |
| M1 | Core + alert path: registry, events (`ipcam.event/v1`), config, dispatcher, notifiers, `test-notify` | ✅ test alert received via ntfy (2026-11-29) | A test alert reaches a phone |
| M2 | Pipeline: gateways (MediaMTX), sources, camera workers, motion / first activity, inactivity, heartbeat, REST API (FastAPI + Swagger) | ✅ live alerts received via ntfy (2026-11-30) | Live camera produces "they're up" and inactivity alerts |
| M3 | Fall detection: `FallAnalyzer`, pose backends, `replay` | ⏳ | Unit tests + staged-fall replays |
| M4 | Deployment: compose (MediaMTX, ipcam, HA, optional Frigate), host hardening, Tailscale + HA setup docs | 🚧 compose + image done | Running 24/7 on the server |
| M5 | HA side: actionable alerts, escalation, privacy mode, dashboard | ⏳ | Family onboarded |

## M2 checklist

- [x] Gateways (`mediamtx`, `static`), `opencv` source, motion detector
- [x] Plugins `first_activity`, `inactivity`; camera workers; heartbeat
- [x] REST API with Swagger; `ipcam run`
- [x] Smoke test against the real camera: API, snapshot, `first_activity` event
- [x] No-magic-values lint (D-013)
- [x] Unit tests for all M2 modules: 347 tests, 99.8 % coverage (frames, motion,
  plugins, gateways, sources, worker, heartbeat, API, runtime, CLI `run`)
- [x] Compose: ipcam as a long-running service (health-checked); example config / `.env`
- [x] Frigate config no longer rewritten inside the repo (seeded into `data/`)
- [x] Real alerts on the phone: "they're up", inactivity and "movement again",
  from the live camera via the gateway (2026-11-30)
- [ ] Known limitation found live: a camera nudge sent a false "Movement again".
  Not fixed by tuning; presence via person detection + tracking / optical
  flow (D-014, with M3)

## Open questions

- Presence tracking for `inactivity` / `first_activity` (D-014): Frigate's
  person events, the M3 pose model with a tracker, optical flow, or a mix?
- Strict type checker (basedpyright / mypy) alongside ruff?
- Confirm proposed decision [D-001](../architecture/decisions.md).
