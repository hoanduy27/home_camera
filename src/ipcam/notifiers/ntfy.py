"""Notifier for `ntfy <https://ntfy.sh>`_ (hosted or self-hosted)."""

import base64

import httpx

from ipcam.events import Event, Severity
from ipcam.notifiers.base import DEFAULT_TIMEOUT_S, HttpNotifier, notifiers

_PRIORITY = {Severity.INFO: 3, Severity.WARNING: 4, Severity.CRITICAL: 5}
_EMOJI_TAG = {
    Severity.INFO: "information_source",
    Severity.WARNING: "warning",
    Severity.CRITICAL: "rotating_light",
}


def _header_value(text: str) -> str:
    """Encode *text* for an HTTP header; non-ASCII uses RFC 2047 (ntfy decodes it)."""
    if text.isascii() and text.isprintable():
        return text
    encoded = base64.b64encode(text.encode()).decode("ascii")
    return f"=?UTF-8?B?{encoded}?="


@notifiers.register("ntfy")
class NtfyNotifier(HttpNotifier):
    """Publish to an ntfy topic; attaches the snapshot when present.

    Treat the topic name as a secret on public servers, or use an access
    token on a server with access control.
    """

    service = "ntfy"

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        *,
        topic: str,
        server: str = "https://ntfy.sh",
        token: str | None = None,
        click: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_S,
        client: httpx.Client | None = None,
    ) -> None:
        """Publish to *topic* on *server*; *click* is a URL opened on tap."""
        if not topic:
            msg = "ntfy topic must not be empty"
            raise ValueError(msg)
        super().__init__(timeout=timeout, client=client)
        self._server = server.rstrip("/")
        self._topic = topic
        self._click = click
        self._auth = {"Authorization": f"Bearer {token}"} if token else {}

    def send(self, event: Event) -> None:
        """Publish *event* (JSON without snapshot, file upload with one)."""
        tags = [_EMOJI_TAG[event.severity], event.type]
        if event.snapshot is None:
            payload: dict[str, object] = {
                "topic": self._topic,
                "title": event.title,
                "message": event.message or event.title,
                "priority": _PRIORITY[event.severity],
                "tags": tags,
            }
            if self._click:
                payload["click"] = self._click
            self._request("POST", self._server, json=payload, headers=self._auth)
            return
        headers = {
            **self._auth,
            "Title": _header_value(event.title),
            "Message": _header_value(event.message or event.title),
            "Priority": str(_PRIORITY[event.severity]),
            "Tags": ",".join(tags),
            "Filename": "snapshot.jpg",
        }
        if self._click:
            headers["Click"] = self._click
        self._request(
            "PUT", f"{self._server}/{self._topic}", content=event.snapshot, headers=headers
        )
