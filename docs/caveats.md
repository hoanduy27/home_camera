# Safety caveats

- Video fall detection is **not a medical device**. It will miss some falls
  (occlusion, poor light, rooms without cameras) and will raise false alarms.
- Cameras are kept out of bathrooms and bedrooms; those rooms rely on ambient
  sensors (mmWave radar) once installed.
- **Test alerts monthly** with `ipcam test-notify` and confirm every family
  phone receives them. Run `uv run task gateway:test` at the same time to
  confirm every camera still delivers video.
- Always keep a **nearby person** (neighbour or local contact) in the
  escalation chain — remote family cannot physically help in time.
- A dead-man's-switch heartbeat alerts the family if the server, camera power
  or internet goes down; silence is not the same as "all is well".
