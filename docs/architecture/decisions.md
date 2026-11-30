# Decisions

Short architecture decision records. Newest last. Never edit a decided record's
substance — supersede it with a new one.

## D-001 — Run YOLO-pose via OpenVINO in production { #d-001 }

- **Status:** superseded by [D-019](#d-019) (2026-11-30)
- **Context:** the target server is a small always-on machine whose RAM is
  shared with Frigate and Home Assistant, often with an Intel iGPU and no
  CUDA. `ultralytics` pulls in PyTorch (GBs on disk, ~1 GB+ RAM).
- **Decision:** use YOLO-pose as the model; export once with `ultralytics` on a
  dev machine; the server runs the OpenVINO IR. Both are pose backends, so
  either can be selected in config.
- **Consequences:** small footprint and iGPU acceleration on Intel hosts; an
  extra export step. Hosts with other accelerators pick another backend.
  Ultralytics weights are AGPL-3.0 — fine for private use; revisit
  (e.g. RTMPose, Apache-2.0) if the repo is published under another licence.

## D-002 — ipcam reads Frigate's go2rtc restream { #d-002 }

- **Status:** superseded by [D-005](#d-005) (2026-11-29)
- **Context:** cameras — especially phones and cheap IP cameras — have
  limited CPU, Wi-Fi and power; every extra client adds load.
- **Decision:** ipcam consumes the Frigate restream, not the camera directly.
- **Consequences:** ipcam depends on Frigate being up; the heartbeat covers
  that failure.

## D-003 — All services as Docker containers { #d-003 }

- **Status:** accepted (2026-11-29)
- **Decision:** MediaMTX, Home Assistant, ipcam and (optionally) Frigate in
  one docker-compose stack; no HA OS VM. Secrets reach containers only as
  environment variables from `.env`; committed configs hold none.
- **Consequences:** lower RAM; HA add-ons unavailable (use standalone
  containers instead).

## D-004 — Tailscale over Cloudflare Access { #d-004 }

- **Status:** accepted (2026-11-29)
- **Decision:** Tailscale with Google sign-in, node shared with invited
  family only; no port forwarding.
- **Consequences:** each family phone needs the Tailscale app; Cloudflare
  Access rejected because it works poorly with the HA mobile app.

## D-005 — MediaMTX gateway on the home machine { #d-005 }

- **Status:** accepted (2026-11-29)
- **Context:** the system must accept any camera (phones, IP cameras, ONVIF,
  cameras off the home network), and analysis must not depend on camera type
  or on Frigate. Analysis runs on a home machine, not the cloud: video stays
  in the house, no upload bandwidth, local accelerator available.
- **Decision:** a media gateway separates cameras from consumers. MediaMTX is
  the default: it pulls RTSP/HTTP from LAN cameras and accepts SRT/WHIP/RTSP
  pushes from remote cameras over Tailscale, exposing `rtsp://gw/<camera_id>`.
  ipcam talks to it through a `MediaGateway` registry so go2rtc can be added
  as another backend. Frigate becomes an optional reader.
- **Consequences:** one more container; standard protocols only (no custom
  video protocol). Supersedes D-002.

## D-006 — Versioned camera catalog and event schema { #d-006 }

- **Status:** accepted (2026-11-29)
- **Decision:** the only formats we define are a camera catalog (single
  source of truth for gateway/Frigate/ipcam config) and the
  `ipcam.event/v1` JSON event schema. See
  [Media gateway & protocols](ingest/media-gateway.md#our-own-formats).
- **Consequences:** consumers (HA, MQTT subscribers) can rely on a stable
  contract; breaking changes need a version bump.

## D-007 — Credential-leak scanning with betterleaks { #d-007 }

- **Status:** accepted (2026-11-29)
- **Context:** the project handles camera passwords, bot tokens, webhook IDs
  and Healthchecks URLs.
- **Decision:** `task secrets` scans every file git would commit with
  betterleaks (pinned version, installed by `task tools`) and is part of
  `task check`; `task secrets:history` scans all commits.
- **Consequences:** needs Go to install the scanner; false positives are
  silenced by fingerprint in `.betterleaksignore`, never by disabling rules
  wholesale.

## D-008 — Feature branches, protected `main`, CI on every PR { #d-008 }

- **Status:** accepted (2026-11-29)
- **Decision:** no direct commits or pushes to `main`; work lands through
  PRs from `feat/…`/`fix/…`/`docs/…`/`chore/…` branches. Local git hooks
  (`.githooks/`) block commits and pushes on `main`; GitHub branch
  protection requires the CI checks (credential scan, lint, unit tests on
  3.12/3.13, docs build) to pass before merging.
- **Consequences:** every change is reviewed by CI; the initial commit on
  `main` was the only direct one.

## D-009 — FastAPI with OpenAPI/Swagger for ipcam's REST API { #d-009 }

- **Status:** accepted (2026-11-29), to be built in M2
- **Decision:** ipcam's HTTP API uses FastAPI so the OpenAPI schema and
  Swagger UI (`/docs`) are generated from typed models and stay in sync with
  the code.
- **Consequences:** adds FastAPI + an ASGI server (uvicorn) as runtime
  dependencies.

## D-010 — Apache-2.0 licence { #d-010 }

- **Status:** accepted (2026-11-29)
- **Context:** the repository is public; without a licence nobody may reuse
  it.
- **Decision:** Apache-2.0 — permissive, with an explicit patent grant.
- **Consequences:** AGPL-3.0 components (Ultralytics YOLO code/weights) are
  never vendored or made a required dependency; they stay an optional
  dev/export tool or optional extra that users install themselves. A
  permissively licensed pose model (e.g. RTMPose) remains the fallback if
  that becomes a problem. Refines [D-001](#d-001).

## D-011 — OpenCV (FFmpeg backend) for decoding and motion { #d-011 }

- **Status:** accepted (2026-11-29)
- **Context:** ipcam must decode RTSP from the gateway, detect motion and
  encode JPEG snapshots, on a modest CPU.
- **Decision:** `opencv-python-headless` for all three: its FFmpeg backend
  reads RTSP over TCP (`OPENCV_FFMPEG_CAPTURE_OPTIONS`), and its image ops
  cover the motion detector and JPEG encoding. A grabber thread keeps only
  the latest frame so analysis never lags the live picture.
- **Consequences:** the image grows from 144 MB to 416 MB (OpenCV's bundled FFmpeg
  and NumPy); one dependency instead of
  separate decoder (PyAV) and image (Pillow) libraries. Swappable through
  the `sources` registry.

## D-012 — Heartbeat reports failure actively { #d-012 }

- **Status:** accepted (2026-11-29)
- **Decision:** the heartbeat pings `<url>` while every camera delivers
  frames and `<url>/fail` (with the reason) as soon as one goes stale,
  instead of only going silent. Silence still covers ipcam, server, power and
  internet failures. A startup grace period of `max_frame_age_s` avoids
  false failures while cameras connect.
- **Consequences:** a stopped camera alerts within minutes rather than after
  the service's grace period; requires a Healthchecks.io-compatible service.

## D-013 — No magic values, enforced by lint { #d-013 }

- **Status:** accepted (2026-11-29)
- **Decision:** ruff `PLR2004` flags literals of every type in comparisons;
  flake8 runs wemake `WPS432` for magic numbers anywhere; `task lint` fails
  if either is silenced with `noqa`. Tests are exempt.
- **Consequences:** limits and thresholds are named, documented constants;
  an extra linter (flake8 + wemake) runs only that one rule.

## D-014 — Presence from learned detection, not tuned pixel thresholds { #d-014 }

- **Status:** accepted (2026-11-30)
- **Context:** in the M2 live test a camera nudge sent a false
  `inactivity.cleared` ("Movement again") with nobody in view. Frame
  differencing cannot tell a person moving from the whole view moving; any
  threshold that catches people also catches camera bumps.
- **Decision:** keep M2's pixel motion as a cheap trigger only, without
  further hand-tuned heuristics (global-shift checks, larger areas). Presence
  and "movement again" will come from a person detector (YOLO / the M3 pose
  model) with tracking and/or optical flow, which separates a person's
  movement from camera motion.
- **Consequences:** until then `inactivity.cleared` can be false; the caveat
  is documented and the improvement is tracked in Progress. Thresholds are
  not tuned to individual recordings.

## D-015 — Detector stage and a contributor toolkit before M3 { #d-015 }

- **Status:** accepted (2026-11-30)
- **Context:** the project will become a toolkit that people extend in
  every layer. Registries already make gateways, sources, plugins and
  notifiers pluggable, but motion detection is wired into the core (`Frame`
  fields, the worker, a `MotionConfig`). Adding pose, tracking or optical
  flow (M3, [D-014](#d-014)) would mean editing the core for each one. The
  planned pose-backend registry ([D-001](#d-001)) would have served only
  fall detection.
- **Decision:** add **M2.5** before M3:
    1. A **detector stage**: a `detectors` registry. Detectors declare
       `provides` / `requires` typed annotation keys, are ordered by
       dependency per camera, and add annotations to an immutable frame.
       Motion becomes the first detector. Pose runtimes become detectors that
       provide `PEOPLE`, replacing the pose-backend registry.
    2. **Plugins declare `requires`**; startup fails when a camera's
       detectors don't provide a plugin's needs. Nothing is added implicitly.
    3. A stable public **`ipcam.sdk`**, and an **`ipcam.testing`** kit with
       contract tests for every component kind.
    4. **`ipcam new <kind> <name>`** scaffolding, plus an example external
       package that CI installs and tests.
- **Consequences:** M3's pose, tracker and fall plugin are written once
  against the new contracts. The config schema changes: `motion:` moves
  under `detectors:`. While the project is pre-release, the old key fails
  with a message saying how to migrate, and isn't silently accepted. The
  SDK is a compatibility promise, so changing it needs a decision record.

## D-016 — `HttpNotifier` joins `ipcam.sdk` { #d-016 }

- **Status:** accepted (2026-11-30)
- **Context:** the first change to the SDK after its initial surface
  ([D-015](#d-015)). Webhook-style notifiers need the same client handling
  and secret-free errors as the built-ins, which use `HttpNotifier`.
- **Decision:** export `HttpNotifier` from `ipcam.sdk`. Its constructor
  (`timeout`, `client`), `service` name and `_request()` behaviour (errors
  without URLs; 429/5xx retryable) are now part of the compatibility promise.
- **Consequences:** the `notifier` scaffold template builds on it.
  `Registry.unregister()` and `ipcam.testing.registered()` are new helpers
  too, but `Registry` is exported as a type, not for third-party mutation;
  `registered()` lives in the test kit.

## D-017 — `PEOPLE` / `TRACKS` vocabulary in `ipcam.sdk.annotations` { #d-017 }

- **Status:** accepted (2026-11-30)
- **Context:** M3 adds the pose and tracker facts that
  [D-015](#d-015)'s vocabulary table planned. They change the SDK, so they
  are recorded.
- **Decision:** `ipcam.sdk.annotations` exports `PEOPLE` (`tuple[Person, ...]`)
  and `TRACKS` (`tuple[Track, ...]`), with `Person`, `Track`, `Keypoint`
  (COCO-17 indices) and `KEYPOINT_COUNT`.
    - `Person` holds a box `(x1, y1, x2, y2)` in frame pixels, a score,
      `keypoints` (17 × 2) and `keypoint_scores` (17). The arrays are
      read-only.
    - `Track` holds `track_id`, the latest `person`, `first_seen`,
      `last_seen` and `matched`.
    - Detector `status()` keys `ms_mean` and `ms_p95` are reserved: the
      stage sets them.
- **Consequences:** any pose model that outputs COCO-17 keypoints can
  provide `PEOPLE` without plugin changes. `ipcam.testing.make_person()`
  builds standing or lying skeletons for tests.

## D-018 — Optional event `subject`; cooldowns per subject { #d-018 }

- **Status:** accepted (2026-11-30)
- **Context:** cooldowns were keyed by `(camera, plugin, type)`. With
  several people in view, a second person's `fall.confirmed` within the
  30 s critical cooldown of the first was suppressed. Critical alerts are
  where suppression hurts most.
- **Decision:** `Event` gains an optional `subject` (e.g. `"track:7"`). The
  cooldown key becomes `(camera, plugin, type, subject)`. `ipcam.event/v1`
  gains the optional field `subject`, present only when set, so existing
  payloads are unchanged and v1 stays compatible. `Plugin.event()` takes
  `subject=`. `fall_detection` sets `track:<id>`; other plugins leave it
  unset and behave as before.
- **Consequences:** each person gets their own cooldown. A tracker that
  splits one person into several tracks could send repeat alerts; that is
  the safer error for falls.

## D-019 — Default pose model: RTMO (`rtmo_pose`) on OpenVINO { #d-019 }

- **Status:** accepted (2026-11-30). Supersedes [D-001](#d-001).
- **Context:** M3 built two pose detectors so the default could be chosen by
  measurement, not up front: `yolo_pose` (YOLO11n-pose, AGPL-3.0 weights,
  OpenVINO IR) and `rtmo_pose` (RTMO-s, Apache-2.0, ONNX on OpenVINO or ONNX
  Runtime). Both were replayed on a live staged-fall session from a raised
  camera in a real room: six falls (toward the camera, sideways, partly hidden
  under a chair, walking in, curled up), one quick fall, and sitting on a
  chair, lying down slowly and picking something up.
- **Evidence** (`ipcam replay --expect`, `fall.confirmed`, after the M3 fall
  fixes):

    | | Hits | Misses | False alarms | Cost per frame (laptop-class Intel CPU) |
    |---|---|---|---|---|
    | `rtmo_pose` (rtmo-s) | 5 | 0 | 0 | ~85–120 ms |
    | `yolo_pose` (yolo11n-pose) | 4 | 1 | 0 | ~40–65 ms |

    YOLO's miss is a detector failure: it lost a person lying partly
    hidden under a chair for ~40 s, where RTMO tracked them in every frame.
    Fallen people are often partly hidden, so this is the case that matters.
- **Decision:** `rtmo_pose` with `rtmo-s` and the OpenVINO runtime is the
  documented default. `yolo_pose` stays a supported alternative for hosts
  where its lower cost matters more, and `yolo_pose_ultralytics` stays for
  development and NVIDIA hosts.
- **Consequences:** the default is Apache-2.0 like this repository
  ([D-010](#d-010)), so no AGPL weights are needed. It costs about twice as
  much per frame as YOLO, which is well inside the 500 ms budget at
  `analysis_fps: 2`. The cost on the target server is still measured in M3
  and recorded in [Example setup](../deployment/example-setup.md). The
  evidence is one room and one person; revisit when more clips exist (for
  example with `rtmo-m`, or a learned fall scorer).

