# Changelog

Dated log of development changes, newest first. One entry per change set:
what changed, why, and which milestone it advances.

## 2026-11-30

- **M3: default pose model is RTMO ([D-019](../architecture/decisions.md#d-019)).**
  The integrator replayed the live staged-fall session with both detectors
  on the fixed fall logic: `rtmo_pose` (rtmo-s, OpenVINO) gets 5 hits, 0
  misses and 0 false alarms; `yolo_pose` gets 4/1/0, because it loses a
  person lying partly hidden under a chair. RTMO costs ~85–120 ms per
  frame against ~40–65 ms, well inside budget at 2 fps. D-001 is
  superseded. Config examples, the compose override and the pose, fall and
  detector pages now use `rtmo_pose`. `config.example.yaml` also had a wrong
  RTMO path (`rtmo-s.onnx`; the model is a folder). The live re-test with
  the household on the fixed logic is still open.

- **M3: falls that end curled up, not lying.** The integrator's
  frame-by-frame review found a second real fall in `a3` (~74 s): down
  within a second, then curled up on the side for 17 s (torso ~30°,
  compact box at 0.38 H). `rtmo_pose` missed it, because the posture was
  never "lying" (2 of 4 cues). Worse, the curled frames counted as
  upright, and after 10 s the person's height scale shrank to their curled
  height.
    - **Down instead of lying:** a fall now ends *down*, meaning at floor
      level (≤ 0.5 H) or lying. It must be reached from standing tall
      within the drop window.
    - **Upright** now requires being clear of the floor.
    - **The scale `H`** comes from standing observations only. It is
      anchored to the last time the person stood (new `scale_memory_s`,
      120 s), so it doesn't drift while they're down.
    - **Confirmation waits** while someone is getting up (upright, not yet
      for `recover_s`).
    - **Boxes at the frame edge** are never floor level or the end of a
      collapse. A sliver of someone walking out at the side was suspected.
    - **Result on the corrected labels:** rtmo 5 hits, 0 misses, 0 false
      alarms; yolo 4/1/0 (aside #2 is the detector-loss case). `b` is
      still suspected only, and the look-alikes are silent.
    - **Fixtures:** `pose-live-a3.json` extended to 100 s.
    - `fall-detection.md` gives the reason for `drop_window_s` = 2 s (frames
      lost to motion blur at 2 fps) and how it scales with `analysis_fps`.
    - **Thin margin, stated in the known limits:** the slow lie-down's fast
      kneel reaches 0.51 H on YOLO.

- **M3: fall detection rebuilt on the live staged-fall session.** It
  missed 5 of 6 real falls with `rtmo_pose` and 6 of 6 with `yolo_pose`
  (0 false alarms). Root causes, each with a regression test on both
  models' real detections (`tests/fixtures/pose-live-*.json`, boxes and
  keypoints only, no footage):
    - **The hip-drop gate vetoed every fall seen from above.** Hips travel
      only 0.2–0.3 H in the image while the box collapses. A *collapse
      score* (mean of box-height shrink, top-edge drop and hip drop, all in
      units of the person's upright height) replaces it.
    - **The torso angle overruled the box.** Falls toward the camera keep
      the 2D torso at 7–43°. *Lying* now needs 2 of 4 cues (torso angle,
      wide box, head at or below hips, box ≤ 0.5 H), and none vetoes.
    - **A collapse followed by the person vanishing** (YOLO lost a
      half-hidden fallen person for 28–40 s) now raises a suspicion when
      they vanish in place: not at the frame edge, and nobody already
      tracked is on the spot.
    - **Standing to lying in one observation:** the collapse and the lying
      posture must coincide (within the 2 s drop window). This is what
      separates the live slow lie-down (kneel fast, lie down seconds later)
      from a fall toward the camera with the same end posture. The old
      "lying within 3 s of the drop" let it through on YOLO.
    - **Tracker: tentative tracks.** A one-frame duplicate box lived on and
      took over the fallen person after two frames were lost to motion blur.
      New tracks are now dropped if they miss their second frame.
    - **Recovery:** leaning forward while getting up no longer restarts the
      clock; only lying down again does.
    - **Swappable scorer:** `FallAnalyzer` takes a `FallScorer` (the
      built-in `HeuristicScorer`), so a learned skeleton-sequence classifier
      can replace it later.
    - **Options:** `posture_window_s` is gone; added `vanish_s`,
      `lying_height` and `min_lying_cues`. `drop_window_s` is now 2 s
      (covering the frames lost to motion blur). `drop_fraction` stays 0.3.
      On the live clips: falls score 0.33–0.43 where lying starts,
      look-alikes ≤ 0.25. `rtmo_pose` confirms all 4 labelled falls, `b`
      is suspected only, and the look-alikes are silent.
    - **Known false alarm, widened:** lying down in one quick movement, onto
      a sofa as well as a floor-level bed, looks like a fall (Safety caveats).

- **M3 fixes from integration with the real models.**
    - **Tracker kept no identity through a fall (blocking):** on real
      YOLO-pose and RTMO output the upright and lying boxes overlap by
      IoU ~0.13. The fall started a new track already lying, so
      `fall_detection` never fired. A second association stage now pairs
      leftovers by body-point distance (at most one body length), so the
      fallen person keeps their track. A regression test runs tracker →
      `FallAnalyzer` on both models' real detections of a synthetic fall
      clip: one `fall.confirmed`, same track. The fixtures store boxes and
      keypoints only.
    - **Per-person cooldowns** ([D-018](../architecture/decisions.md#d-018)):
      events gain an optional `subject` (`track:<id>` for falls) that is part
      of the cooldown key. A second person's fall is no longer swallowed by
      the first one's 30 s cooldown.
    - **Docs:** the RTMO zip unpacks flat (`end2end.onnx` + JSON), so
      `model: /models/rtmo-s` works as is.
    - Measured by integration on a laptop CPU: `yolo_pose` ~35 ms mean (p95
      55), `rtmo_pose` (rtmo-s) ~85 ms (p95 112). Keypoints match the upstream
      libraries: RTMO exactly, YOLO within 1–1.6 px.
- **M3 code: pose, tracking, fall detection, replay.**
    - Three pose detectors provide `PEOPLE`. `yolo_pose` runs on OpenVINO and
      `yolo_pose_ultralytics` on PyTorch; they share one YOLO-pose decoder.
      `rtmo_pose` (RTMO, Apache-2.0) runs on OpenVINO or ONNX Runtime, with a
      decoder matching rtmlib's conventions. Both decoders are pure NumPy,
      tested with synthetic tensors. Runtimes are optional extras
      (`openvino`, `onnxruntime`, `ultralytics`), imported only when
      configured. No weights are shipped and no default model is chosen; the
      model path comes from config.
    - The `tracker` follows people with greedy IoU matching, with keypoints
      breaking ties. It keeps a track through `max_missed_s` of missed
      detections.
    - The pure `FallAnalyzer` and the `fall_detection` plugin: a sudden hip
      drop followed by a lying posture is suspected, staying down for
      `confirm_s` confirms, and getting up recovers. Missing detections never
      reset the timer. Tests cover sitting down quickly, lying down slowly, a
      raised sofa, two people with one falling, and recovery. One false alarm
      is known by design: dropping quickly onto a floor-level bed.
    - The stage times every detector; `/cameras` shows `ms_mean` / `ms_p95`.
    - `ipcam replay` runs clips through a camera's pipeline and scores them
      against versioned labels (`--expect`), with a summary table, `--json`
      output and per-detector cost.
    - The image takes `--build-arg EXTRAS=openvino`, and
      `deploy/pose/compose.override.yaml` mounts the models read-only.
    - The pose page explains how to get each model.
    - The vocabulary in `ipcam.sdk.annotations` grows
      ([D-017](../architecture/decisions.md#d-017)).
- **M2.5 done (integration).** On the real camera through MediaMTX, "they're
  up" and inactivity fired live with the detector stage. A scripted clip gave
  the same events at the same media-time offsets in the M2, M2.5a, M2.5b and
  M2.5c images. Also verified:
  - a detector failing on every frame reaches the heartbeat as `/fail`;
  - a camera URL carrying a login doesn't leak it into `last_error` or logs;
  - a detector scaffolded with `ipcam new --package` in a clean environment
    passes its contract tests, is discovered through its entry point, and
    runs in the pipeline alongside `motion`.
- **M2.5c: `ipcam new` and the example package.** `ipcam new <kind> <name>`
  scaffolds a working component, its contract test and a docs page, for any
  registry kind. `--package <dir>` targets an external package and writes its
  `pyproject.toml` with the entry point. Tests lint every generated kind with
  the repo's rules and run each generated package's contract test in a
  subprocess. `examples/ipcam-example-plugin` (`night_wander`: sustained
  motion at night) was created with the scaffolder. A new CI job
  (`task example:test`) installs it, runs its tests and checks ipcam
  discovers it. Also: `HttpNotifier` is exported from the SDK
  ([D-016](../architecture/decisions.md#d-016)). `Registry.unregister()` and
  `ipcam.testing.registered()` handle test-only components.
  `check-config` warns about secret-named variables
  (`*PASSWORD*`, `*TOKEN*`, `*SECRET*`) shorter than 12 characters. Such
  values are guessable, and logs only mask secrets of 6 or more characters.
- **M2.5b: `ipcam.sdk` and `ipcam.testing`.** Components now import from
  one public surface, `ipcam.sdk`: base classes, contexts, registries,
  `Frame` / `Key`, `Event` / `Severity`, the standard annotations, and the
  helpers `SustainedSignal` (generalised from the private `SustainedMotion`)
  and `DailyWindow`. The built-ins use it. `ipcam.testing` (extra
  `ipcam[testing]`) adds fakes and a contract per component kind: every
  built-in passes its contract, and the kit's own tests show each check fails
  on a broken component. The contracts found two real gaps, both fixed:
  plugin errors for `min_motion_s`, `window` and `active_hours` didn't name
  the option. Detectors gained an optional `status()`, so the core no longer
  names `MOTION`. **API change:** `/cameras.detectors` is now a map of
  instance → status (`motion`: `ratio`, `moving`, `last_moving`), and
  `last_motion_time` is gone; nothing external read it. `last_error`, which
  reaches `/cameras` and the heartbeat service, now masks secrets the same
  way logs do. The contributing page documents the contract tests and the
  rule that exception messages never contain secrets.
- **Persistent analysis failures alert (M2.5a).** Since M2.5 a detector or
  plugin that fails is contained, so the camera keeps delivering frames. On
  its own, that would leave the heartbeat green while `inactivity` silently
  sees nothing: a weakened alert path. The camera status now records when
  analysis started failing on every frame (any detector or plugin; cleared by
  the first clean frame). After `max_frame_age_s` the heartbeat reports
  `/fail` with `camera X: analysis failing for Ns: <error>`, and `/health`
  turns `degraded` (new field `analysis_failing_s`). Found in integration
  review.
- **M2.5a: detector stage built.** Motion detection moved out of the core
  into the `motion` detector (`ipcam.detectors`), with the same algorithm and
  defaults. It now also reports the changed region's bounding box. Frames are immutable and
  carry typed annotations (`Key[T]`, `MOTION`) instead of `motion` / `moving`
  fields. Each camera lists `detectors:`, which are ordered by
  `provides` / `requires`. Startup rejects gaps, duplicates and cycles. Plugins
  declare `requires` (`first_activity` and `inactivity` need `MOTION`), and a
  camera whose detectors don't provide them fails to start, naming the
  detectors that would. The old camera-level `motion:` key fails with a
  migration hint. A failing detector is logged once and shown as `last_error`
  in `/cameras`, which also lists the camera's detectors. Dependent detectors
  and plugins skip that frame.
  **Config change:** move `motion:` under `detectors:` (see
  `config.example.yaml`).
- **M2.5 planned: contributor toolkit (D-015).** ipcam is to become a
  toolkit people extend in every layer. Before M3, motion moves out of the
  core into a new **detector stage**: typed annotations with `provides` /
  `requires`, ordered per camera. Pose and tracking become detectors, and
  plugins declare what they need. Also planned: a public `ipcam.sdk`, contract
  tests in `ipcam.testing`, `ipcam new` scaffolding and an example external
  package. New architecture pages: *Detectors* (`motion`, `yolo_pose`,
  `tracker`) and *Contributing*. M3 is refined to build on this. Pose:
  both YOLO-pose (AGPL weights, user-supplied) and RTMO (Apache-2.0) are
  built in M3, and the default is chosen from real test results.
- **Architecture docs grouped by layer.** Pages now sit under *Ingest*
  (media gateway), *Analysis* (ipcam service, Frigate), *Plugins* (plugin
  model and motion detection, plus one page per plugin: `first_activity`,
  `inactivity`, fall detection) and *Alerting & access* (Home Assistant,
  remote access); *Decisions* stays as the cross-layer log. *Example setup*
  moved to *Deployment*, which describes concrete hardware. The overview has
  a layer table and a diagram grouped by layer.
- **M2 done.** Live test with the real camera through the gateway, ipcam in
  its container: "Up and moving" (info), "No movement for 2 min" (warning,
  with snapshot) and "Movement again" (info) all reached the phone via ntfy,
  with no delivery failures. Test thresholds: 2 min inactivity, windows
  `always`.
- **False "Movement again" found (D-014).** Snapshots showed the camera had
  shifted, not a person moving. Decided not to patch frame differencing with
  more tuned thresholds; presence will come from a person detector with
  tracking / optical flow. Caveat documented.
- **API on port 8001.** The default API port moves from 8000 to 8001 so
  ipcam doesn't clash with the docs server (`task docs:serve`).
- **Lesson: set `TZ`.** With `TZ=UTC` on a UTC+7 host, alert texts showed
  UTC times, and the daily windows (`05:00-12:00`, active hours) would sit
  7 h off. The deployment docs now call this out.

## 2026-11-29

- **Frigate config out of the repo.** Frigate rewrote the tracked
  `deploy/frigate/config.yml` (it stamps `version:`). It now gets a writable,
  git-ignored `data/frigate/config/`, seeded once from the template by a
  one-shot `frigate-config` service; its database persists there too.
- **ipcam deployed as a service.** The image runs `ipcam run` (API on 8000,
  416 MB with OpenCV); compose restarts it and health-checks `/health`. The
  example config and `.env` cover gateway, camera, plugins, heartbeat and
  API token. Verified in a container against the real camera.
- **M2 unit tests.** All M2 modules tested (347 tests, 99.8 % coverage),
  including the API's OpenAPI/Swagger contract and a real FFmpeg round trip.
  Found and fixed a bug: the first inactivity alert of a morning could come
  up to 30 s early because night-time leaked into the fresh count.
- **M2 in progress.** Gateways (`mediamtx`, `static`), OpenCV/FFmpeg source
  with latest-frame grabbing (D-011), motion detector, `first_activity` and
  `inactivity` plugins, camera workers with reconnect backoff, heartbeat with
  active `/fail` reporting (D-012), REST API (FastAPI, Swagger at `/docs`,
  bearer token) and `ipcam run`. Smoke-tested against the real camera; unit
  tests for frames, motion and plugin helpers at 100 %.
- **No magic values, enforced.** ruff `PLR2004` now covers strings and bytes
  too; flake8 runs wemake's `WPS432` for magic numbers anywhere; `task lint`
  fails if either is silenced with `noqa`. Existing limits named
  (`GREY_LEVELS`, `MIN_WIDTH`, `MAX_PORT`, `MIN_TOKEN_LENGTH`).
- **M1 done.** `ipcam test-notify`, run from the ipcam container on the
  compose network, delivered a critical test alert with snapshot to a real
  phone via ntfy. Home Assistant webhook delivery is pending its automation
  (M5).
- **Camera tuning findings.** At app defaults (1080p30, ~20 Mbit/s) the phone
  camera dropped ~250 RTP packets/s on its 2.4 GHz link, and WebRTC viewer
  lag grew over time. At 960×720 / 15 fps / ~2.5 Mbps setting: 1.55 Mbit/s,
  zero loss, no lag drift, phone 16 °C cooler. Documented on *Example
  setup*; generic guidance added to *Deployment*.
- **Docs: Mermaid viewer.** Every diagram gets zoom in/out, reset and
  fullscreen controls, drag-to-pan, Ctrl/⌘ + wheel and pinch zoom,
  keyboard shortcuts, fit-and-centre in fullscreen, and a CSS fallback where
  the Fullscreen API is missing (iPhone). Works with instant navigation.
  Covered by Playwright browser tests run in CI (`task docs:e2e`).
- **Gateway end-to-end test.** `scripts/test-gateway.sh` / `task gateway:test`:
  camera delivery, read/publish permission matrix, RTSP + SRT test-pattern
  ingest, cleanup; PASS/FAIL output with credentials redacted; exit codes
  0/1/2. Verified against the real phone (11/11) and run in CI with
  `--no-cameras`. Confirmed the phone's IP Webcam stream: port 8080,
  H.264 1080p30 + G.711, Digest auth; ~20 Mbit/s at default settings.
- **Docker.** Multi-stage, non-root `Dockerfile` (144 MB); `docker-compose.yml`
  with MediaMTX, Home Assistant, ipcam (on demand until M2) and Frigate
  (profile `nvr`); credential-free `deploy/` configs with secrets injected
  from `.env`; *Deployment* guide; `docker:*` tasks; CI job building and
  smoke-testing the image. D-003 accepted. Verified MediaMTX auth and
  env-injected camera sources locally; readiness uses the API's `available`
  field.
- **CI on every PR**, not only PRs to `main`, so stacked PRs are checked too.
- **Registry auto-discovery.** Registries import every module of their
  package on first use, so built-ins are found purely through their
  `@register` decorators (the hardcoded module list is gone); registries
  track themselves for `ipcam plugins`.
- **Licence.** Apache-2.0 (D-010).
- **M1 — core alert path.** `Registry[T]` (decorator + lazy entry points,
  option checking), `Event`/`Severity` with the `ipcam.event/v1` JSON form,
  YAML config with `${VAR:-default}` expansion (pydantic-validated),
  `Dispatcher` (severity routes, per-key cooldowns, retries with backoff,
  parallel delivery, failures contained), notifiers `log`, `ntfy`,
  `homeassistant`, `telegram` (errors never include URLs/tokens), log
  redaction of env-provided secrets, CLI `check-config` / `plugins` /
  `test-notify` with a bundled test snapshot. `config.example.yaml` and
  `.env.example` (incl. per-camera RTSP username/password) are validated by
  tests. 153 tests, 99.7 % branch coverage.
- **Git workflow & CI.** Remote `hoanduy27/home_camera`; feature branches
  only, `main` protected (hooks + branch protection); GitHub Actions CI on
  PRs: credential scan, lint, tests (3.12/3.13), docs (D-008).
- **REST API planned** with FastAPI + Swagger UI for M2 (D-009).
- **Camera/analysis split.** A media gateway (MediaMTX, go2rtc later via a
  `MediaGateway` registry) now separates cameras from consumers; analysis
  runs on a home machine; Frigate becomes optional. New page *Media gateway &
  protocols*; decisions D-005 (gateway, supersedes D-002) and D-006 (camera
  catalog + `ipcam.event/v1` schema).
- **Credential-leak scanning.** `task secrets` / `secrets:history` with
  betterleaks (pinned `v2.0.0-rc.16`, `task tools`), wired into `task check`
  (D-007). `task` itself now ships as the `go-task-bin` dev dependency so
  `uv run task …` works without a system install.
- **Docs made hardware-agnostic.** Architecture pages now describe generic
  cameras and hosts; the J7 Prime / Inspiron specifics moved to a new
  *Example setup* page. CLAUDE.md gains a rule to keep docs and code
  device-independent.
- **M0 — scaffolding.** uv package `ipcam` (src layout, Python ≥3.12); ruff
  with `select = ["ALL"]`; pytest with strict config and 90 % branch-coverage
  gate; Taskfile (`fmt`, `lint`, `test`, `check`, `docs:*`); Zensical docs.
- **Docs structure.** Added *Architecture* (overview + per-component deep
  dives + decision records) and *Progress* (milestones + this changelog).
- **CLAUDE.md** with project conventions, including the rule that every change
  updates *Progress* and, when design changes, *Architecture*.
