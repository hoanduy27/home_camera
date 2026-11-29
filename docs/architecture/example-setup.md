# Example setup

!!! note
    This is **one** concrete deployment, kept here as a worked example. Nothing
    else in the system depends on these devices; any camera that streams video
    and any always-on Linux host that runs Docker will do.

## Camera: old Android phone

- Rooted Samsung Galaxy J7 Prime, LineageOS 18.1 (Android 11).
- **IP Webcam** app: `http://<ip>:8080/video` (MJPEG) and
  `rtsp://<ip>:8080/h264_ulaw.sdp` (RTSP). Username/password set in the app.
- Worn battery that shuts off at 30–35 %: keep it on the charger permanently.
- On the home LAN, so MediaMTX **pulls** its RTSP stream. In `.env`:
  `CAM_LIVING_ROOM_PORT=8080`, `CAM_LIVING_ROOM_STREAM_PATH=h264_ulaw.sdp`, plus
  the username/password set in the app.

### Measured behaviour (2026-11-29)

IP Webcam 1.19 serves everything on **one TCP port, 8080**: web UI, MJPEG
and RTSP. HTTP uses Digest auth; RTSP also requires the login. The app's
server stops whenever its settings screen is open, so the gateway reports
the camera as unavailable until **Start server** is tapped again.

| | App defaults | Tuned |
|---|---|---|
| Video | H.264 Baseline 1920×1080 @ 29.97 fps | 960×720 @ 15 fps |
| Audio | G.711 μ-law 8 kHz mono | (unchanged; can be disabled) |
| Bitrate at the gateway | **19.8 Mbit/s** | **1.55 Mbit/s** |
| RTP packets lost | ~250/s, rising while viewed | 0 |
| Viewer lag | grows over time | constant |
| Phone temperature (hottest sensor / battery) | 67 °C / 39 °C | 51 °C / 35 °C |

The phone's Wi-Fi is 2.4 GHz, 58–72 Mbit/s link rate at −42 dBm. It cannot
sustain ~20 Mbit/s: its send queue overflows, packets are dropped *on the
phone* (the RTSP link is TCP), and viewers such as WebRTC grow their jitter
buffers, so the delay keeps increasing. Tuned settings in IP Webcam: video
resolution 960×720 (or 1280×720), **FPS limit 15**, **video bitrate about
2500 kbps**, local recording off. Leave chunk size at its default.

Also set Android → Apps → IP Webcam → Battery → **Unrestricted**.

## Server: old laptop

- Dell Inspiron 5570 — i5-8250U, Intel UHD 620 iGPU (OpenVINO for Frigate
  detection and pose), 8 GB RAM, Debian.
- 512 GB HDD; an M.2 SSD upgrade is recommended for recordings. Check SMART
  health before relying on the disk.
- 24/7 laptop settings: BIOS charge limit / "Primarily AC use", restore on AC
  power loss, `HandleLidSwitch=ignore`, suspend disabled, wired network.

## Planned sensors

mmWave radar presence/fall sensors (e.g. Aqara FP2, Tuya/Zigbee mmWave) for
bathroom and bedroom, motion/door sensors, possibly a smart speaker.
