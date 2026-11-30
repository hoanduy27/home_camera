# Deployment

!!! info "Status"
    The whole stack runs: gateway, ipcam (`ipcam run`: cameras, plugins,
    heartbeat, REST API), Home Assistant, optional Frigate.

Everything runs with Docker Compose on one always-on Linux machine in the
home. See [Architecture](../architecture/index.md) for how the pieces fit and
[Example setup](example-setup.md) for one concrete machine.

## Files

| File | Purpose |
|---|---|
| `docker-compose.yml` | The stack: `mediamtx`, `ipcam`, `homeassistant`, `frigate` (profile `nvr`) |
| `Dockerfile` | ipcam image: multi-stage uv build, non-root, runtime deps only (~420 MB, mostly OpenCV/FFmpeg); runs `ipcam run` |
| `deploy/mediamtx/mediamtx.yml` | Gateway config — **no credentials**; they are injected as `MTX_*` env vars |
| `deploy/frigate/config.yml` | Optional NVR config **template**; copied once to `data/frigate/config/config.yml` (Frigate edits that copy, never the repo) |
| `.env` (from `.env.example`) | All secrets and per-camera settings; git-ignored |
| `config.yaml` (from `config.example.yaml`) | ipcam config; git-ignored |
| `data/` | Persistent state (Home Assistant, Frigate config/database/recordings); git-ignored |

## First start

```sh
cp .env.example .env               # fill in every value; passwords/token must not be empty
cp config.example.yaml config.yaml # cameras, plugins, notifiers
uv run task docker:config          # validate compose + .env
docker compose run --rm ipcam check-config   # validate config.yaml in the real image
docker compose up -d               # mediamtx + ipcam + homeassistant
docker compose logs -f mediamtx    # expect "[path <camera>] stream is available and online"
uv run task gateway:test           # end-to-end gateway check (see below)
docker compose ps ipcam            # expect "(healthy)"
```

!!! warning "Set `TZ` to the household's timezone"
    `TZ` in `.env` (e.g. `Europe/Berlin`) becomes ipcam's `timezone`. Every
    daily window — the "they're up" window, inactivity active hours — and the
    times in alert texts use it. Left at `UTC` on a non-UTC household, the
    windows silently shift by the offset. After changing `.env` or
    `config.yaml`, recreate the container (`docker compose up -d
    --force-recreate ipcam`): a restart keeps the old environment, and the
    single-file config mount can keep pointing at the old file.

ipcam's API is then at `http://<host>:8001`, with Swagger UI at
`http://<host>:8001/docs` (click *Authorize* and paste `IPCAM_API_TOKEN`).
For example:

```sh
curl -s http://localhost:8001/health
curl -s -H "Authorization: Bearer $IPCAM_API_TOKEN" http://localhost:8001/cameras
curl -s -H "Authorization: Bearer $IPCAM_API_TOKEN" -o snap.jpg \
  http://localhost:8001/cameras/livingroom/snapshot
```

After editing `config.yaml`, apply it with `docker compose restart ipcam`.

Then open Home Assistant on port 8123 to create the owner account, and send
a test alert:

```sh
uv run task docker:test-notify     # = docker compose run --rm ipcam test-notify
```

Optional NVR (recording + person detection):

```sh
docker compose --profile nvr up -d
```

The one-shot `frigate-config` service copies the template to
`data/frigate/config/config.yml` the first time; afterwards Frigate owns that
file (UI edits, migrations) and its database lives next to it. To start over
from the template, delete `data/frigate/config/config.yml`.

On hosts with an Intel iGPU, uncomment the `/dev/dri` device in
`docker-compose.yml` and switch Frigate's detector to OpenVINO.

## Testing the gateway

```sh
uv run task gateway:test                         # everything
uv run task gateway:test -- --cameras livingroom # one camera
uv run task gateway:test -- --no-cameras         # permissions/ingest only
```

`scripts/test-gateway.sh` checks, printing PASS/FAIL and never credentials:

- the control API refuses anonymous requests and answers the read login;
- each pulled camera is delivering video, can be watched with the read
  login, and refuses no-login and publish-login viewers;
- publishers cannot take over a pulled camera's path, and the read login
  cannot publish;
- RTSP and SRT pushes of a test pattern work end to end, and their temporary
  paths disappear afterwards.

Exit code 0 = all passed, 1 = a check failed, 2 = setup problem (gateway not
running, wrong credentials, missing ffmpeg). Exported variables override
`.env`. Run it after any gateway/camera change and with the monthly
`test-notify` check. CI runs it with `--no-cameras` against a throwaway
gateway.

To look at a camera yourself: `vlc --rtsp-tcp rtsp://localhost:8554/<camera>`
and log in with the read credentials.

## Camera stream settings

Analysis samples only a few frames per second, so a modest stream is
better than a sharp one. A bitrate a camera or Wi-Fi link cannot sustain
causes packet loss and a **viewer delay that grows over time**. Start from:

- **720p (or 960×720), 10–15 fps, roughly 1.5–3 Mbit/s**, H.264;
- audio off unless you need it (privacy, and WebRTC audio/video sync adds delay);
- local recording on the camera off (the server records, if wanted).

Check the result in the gateway: `docker compose logs mediamtx` should show
no recurring `RTP packets lost` warnings for the camera, and
`uv run task gateway:test` should pass. See
[Example setup](example-setup.md#measured-behaviour-2026-11-29)
for measured numbers from a phone camera.

## Adding a camera

1. Add `CAM_<ID>_HOST`, `_PORT`, `_STREAM_PATH`, `_USERNAME`, `_PASSWORD`
   to `.env`. Percent-encode special characters in the credentials.
2. Add a path for it in `deploy/mediamtx/mediamtx.yml` (`<id>: {source: publisher}`)
   and a `MTX_PATHS_<ID>_SOURCE` line in `docker-compose.yml`. Camera ids
   use lowercase letters and digits only (no underscores) so the env-var
   form stays unambiguous.
3. Cameras that **push** instead (off the LAN) need no path entry: they
   publish to `srt://<host>:8890?streamid=publish:<id>:<user>:<pass>` or via
   WHIP, using the `GATEWAY_PUBLISH_*` credentials.

## Ports

| Port | Service | Exposure |
|---|---|---|
| 8554/tcp | MediaMTX RTSP | LAN / tailnet (authenticated) |
| 8889/tcp, 8189/udp | MediaMTX WebRTC / WHIP | LAN / tailnet (authenticated) |
| 8890/udp | MediaMTX SRT | LAN / tailnet (authenticated) |
| 9997/tcp | MediaMTX control API | host-local only |
| 8001/tcp | ipcam REST API + Swagger UI (`/health` public, rest token-protected) | LAN / tailnet |
| 8123/tcp | Home Assistant | LAN / tailnet |
| 8971/tcp | Frigate UI (profile `nvr`) | LAN / tailnet |

Never forward these ports on the router; remote access goes through
[Tailscale](../architecture/alerting/remote-access.md).

## Pose detection

`fall_detection` needs a pose detector and the tracker. Their runtime isn't in
the default image, and no model is shipped:

1. Get a model into `./models` (or set `IPCAM_MODELS_DIR`). The
   [Pose](../architecture/detectors/pose.md#getting-a-model) page has the
   commands.
2. Start with the override, which builds ipcam with OpenVINO
   (`--build-arg EXTRAS=openvino`) and mounts the models read-only at
   `/models`:

    ```sh
    docker compose -f docker-compose.yml -f deploy/pose/compose.override.yaml up -d --build
    ```

3. Point a detector at the model and enable the plugin in `config.yaml`
   (see the commented lines in `config.example.yaml`). Then check
   `GET /cameras`: each detector shows `ms_mean` / `ms_p95` per frame, which
   must stay well inside the `1 / analysis_fps` budget.

## Updating

```sh
git pull
docker compose pull
docker compose build ipcam
docker compose up -d
```
