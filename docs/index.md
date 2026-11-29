# ipcam

Ambient safety monitoring for an elderly household: camera-based fall detection,
inactivity alerts and "they're up" notifications, delivered to family members'
phones.

The stack:

- **Frigate** ingests and records the camera streams and runs person detection.
- **ipcam** (this project) analyses frames with plugins — fall detection,
  inactivity, first activity of the day — and sends alerts through pluggable
  notifiers.
- **Home Assistant** gives each family member an account, a dashboard and
  push notifications with acknowledge/escalation.
- **Tailscale** (Google sign-in) restricts remote access to invited family.

!!! warning
    This is a supplement to human care, not a medical device.
    Read the [safety caveats](caveats.md).

See [Architecture](architecture/index.md) for how the pieces fit together and
[Progress](progress/index.md) for what is built so far.
