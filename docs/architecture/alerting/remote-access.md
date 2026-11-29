# Remote access

!!! info "Status: planned (M4)"

**Tailscale**, with the tailnet using Google sign-in.

- The server node is **shared only with invited family emails**.
- Home Assistant login (with 2FA) is a second layer behind the tailnet.
- **No router port forwarding.**
- Family install Tailscale and the HA Companion app on their phones.

Cloudflare Access was considered but works poorly with the HA mobile app
(see [decisions](../decisions.md)).
