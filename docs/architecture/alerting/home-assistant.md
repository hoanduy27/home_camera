# Home Assistant

!!! info "Status: planned (M4–M5)"

Runs as a Docker container (not HA OS) to keep RAM use low.

## Accounts

One account per family member: **non-admin, 2FA on**. Admin stays with the
system owner.

## Alerts

- ipcam posts events to an HA **webhook** with a snapshot.
- An automation sends **actionable** push notifications via the HA Companion
  app to everyone: *I'm handling it*, *Call*, and *I'm OK* (cancel).
- **Escalation:** if nobody acknowledges within ~5 minutes, notify the next
  tier — a nearby neighbour or contact.

## Dashboard

Simple and phone-first: live view (on demand), time of last movement, recent
alerts, privacy-mode toggle.

## Privacy mode

Turns camera analysis/streaming off while ambient sensors (planned mmWave
radar for bathroom/bedroom) keep working. Default posture: snapshots on alert,
live view only on demand.
