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
| M2.5 | Contributor toolkit: detector stage (motion as first detector), plugin `requires`, `ipcam.sdk`, `ipcam.testing` contract tests, `ipcam new`, example external package ([D-015](../architecture/decisions.md#d-015)) | ✅ integrated 2026-11-30: live alerts unchanged, example package discovered | Live alerts unchanged on the real camera after the refactor; example package discovered and tested in CI |
| M3 | Fall detection: `yolo_pose` + `tracker` detectors, `FallAnalyzer` / `fall_detection` plugin, `ipcam replay` with labelled clips | 🚧 code done; replay, live and model choice pending | Unit tests + staged falls detected on replay and live, with false alarms counted on normal-activity clips |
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

## M2.5 checklist

- [x] `detectors` registry + `Detector` base with `provides` / `requires`;
  dependency ordering and startup validation per camera
- [x] Typed annotations (`Key[T]`) on an immutable `Frame`; `MOTION` replaces
  `frame.motion` / `frame.moving`
- [x] `motion` detector (moved from the core, same algorithm and defaults);
  `detectors:` in camera config; old `motion:` key fails with a migration hint
- [x] Plugins declare `requires`; `first_activity` / `inactivity` ported
- [x] `ipcam.sdk` public API (`SustainedSignal`, `DailyWindow` made public)
- [x] `ipcam.testing`: fakes + contract tests for gateways, sources,
  detectors, plugins, notifiers; built-ins pass them
- [x] `ipcam new <kind> <name>` scaffolding (module, test, docs page)
- [x] `examples/ipcam-example-plugin/` installed and tested in CI
- [x] Integration: live "they're up" / inactivity alerts on the real camera
  unchanged after the refactor (2026-11-30; same event timing as M2 on a
  scripted clip through every M2.5 image)

## M3 checklist

- [x] Pose detectors providing `PEOPLE`: `yolo_pose` (OpenVINO),
  `yolo_pose_ultralytics`, and `rtmo_pose` (Apache-2.0); one tested
  decoder per model family; runtimes as optional extras
- [ ] Pose models compared on replays and live (accuracy, false alarms,
  cost); the default recorded as a decision
- [x] `tracker` detector (IoU + keypoints, tolerant of missed detections)
- [x] `FallAnalyzer` (pure, per track) + `fall_detection` plugin
- [x] `ipcam replay <clip>` with `--expect labels.yaml` scoring (per-clip and
  total table, `--json`, per-detector timings)
- [x] Per-detector cost in `/cameras` (`ms_mean`, `ms_p95`) and in replays
- [ ] Image with the OpenVINO extra; model mounted read-only; per-frame cost
  measured on the real host (build arg `EXTRAS` and
  `deploy/pose/compose.override.yaml` done; measurement pending)
- [ ] Staged falls + normal-activity clips recorded (kept out of the repo),
  replayed and scored
- [ ] Live, together with the user (as in M2): a staged fall reaches the
  phone as `fall.confirmed` (critical)

## Open questions

- Default pose model: decided in M3 by measurement. YOLO-pose (AGPL-3.0
  weights, user-supplied) and RTMO (Apache-2.0) are both built and compared
  on replays and live tests (user's decision, 2026-11-30). Settles
  [D-001](../architecture/decisions.md#d-001).
- Presence tracking for `inactivity` / `first_activity` (D-014): Frigate's
  person events, the M3 pose model with a tracker, optical flow, or a mix?
- Strict type checker (basedpyright / mypy) alongside ruff?
- Confirm proposed decision [D-001](../architecture/decisions.md).
