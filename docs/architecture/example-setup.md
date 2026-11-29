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
