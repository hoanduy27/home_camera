# Safety caveats

- Video fall detection is **not a medical device**. It will miss some falls
  (occlusion, poor light, rooms without cameras) and will raise false alarms.
  One is known by design: lying down in one quick movement (flopping onto a
  sofa, a floor-level bed or a mattress) looks like a fall
  ([Fall detection](architecture/plugins/fall-detection.md)). Sitting down
  fast on the floor raises a "possible fall" warning that clears when the
  person gets up.
- Until person detection lands, motion-based alerts react to **any** pixel
  change. A camera nudge can send a false "Movement again" (an inactivity
  alert cleared with nobody there), so never treat that message alone as
  "they're fine" ([D-014](architecture/decisions.md#d-014)).
- Cameras are kept out of bathrooms and bedrooms; those rooms rely on ambient
  sensors (mmWave radar) once installed.
- **Test alerts monthly** with `ipcam test-notify` and confirm every family
  phone receives them. Run `uv run task gateway:test` at the same time to
  confirm every camera still delivers video.
- Always keep a **nearby person** (neighbour or local contact) in the
  escalation chain — remote family cannot physically help in time.
- A dead-man's-switch heartbeat alerts the family if the server, camera power
  or internet goes down; silence is not the same as "all is well".
