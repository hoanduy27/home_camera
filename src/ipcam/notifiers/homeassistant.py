"""Notifier that posts events to a Home Assistant webhook trigger."""

import base64

import httpx

from ipcam.events import Event
from ipcam.notifiers.base import DEFAULT_TIMEOUT_S, HttpNotifier, notifiers


@notifiers.register("homeassistant")
class HomeAssistantNotifier(HttpNotifier):
    """POST ``ipcam.event/v1`` JSON to ``<url>/api/webhook/<webhook_id>``.

    The webhook id acts as a password: anyone who knows it can trigger the
    automation. Keep it in the environment, never in committed config.
    """

    service = "homeassistant"

    def __init__(
        self,
        *,
        url: str,
        webhook_id: str,
        include_snapshot: bool = True,
        timeout: float = DEFAULT_TIMEOUT_S,
        client: httpx.Client | None = None,
    ) -> None:
        """Post to Home Assistant at *url*; optionally embed the snapshot (base64)."""
        if not url or not webhook_id:
            msg = "homeassistant url and webhook_id must not be empty"
            raise ValueError(msg)
        super().__init__(timeout=timeout, client=client)
        self._endpoint = f"{url.rstrip('/')}/api/webhook/{webhook_id}"
        self._include_snapshot = include_snapshot

    def send(self, event: Event) -> None:
        """Post *event* as JSON."""
        body = event.to_dict()
        if self._include_snapshot and event.snapshot is not None:
            body["snapshot_jpeg_b64"] = base64.b64encode(event.snapshot).decode("ascii")
        self._request("POST", self._endpoint, json=body)
