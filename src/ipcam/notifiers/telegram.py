"""Notifier for a Telegram bot posting to one chat (person or family group)."""

import httpx

from ipcam.events import Event, Severity
from ipcam.notifiers.base import DEFAULT_TIMEOUT_S, HttpNotifier, notifiers

_ICON = {
    Severity.INFO: "\N{INFORMATION SOURCE}",
    Severity.WARNING: "\N{WARNING SIGN}",
    Severity.CRITICAL: "\N{POLICE CARS REVOLVING LIGHT}",
}
_MAX_TEXT = 4096
_MAX_CAPTION = 1024


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\N{HORIZONTAL ELLIPSIS}"


@notifiers.register("telegram")
class TelegramNotifier(HttpNotifier):
    """Send a message (or photo with caption) via the Telegram Bot API.

    The bot token is part of every request URL; it never appears in errors
    or logs. Use one notifier instance per chat.
    """

    service = "telegram"

    def __init__(
        self,
        *,
        bot_token: str,
        chat_id: str | int,
        api_url: str = "https://api.telegram.org",
        timeout: float = DEFAULT_TIMEOUT_S,
        client: httpx.Client | None = None,
    ) -> None:
        """Send as the bot *bot_token* to *chat_id*."""
        if not bot_token or not str(chat_id):
            msg = "telegram bot_token and chat_id must not be empty"
            raise ValueError(msg)
        super().__init__(timeout=timeout, client=client)
        self._base = f"{api_url.rstrip('/')}/bot{bot_token}"
        self._chat_id = str(chat_id)

    def send(self, event: Event) -> None:
        """Send *event*; info events are delivered silently."""
        text = f"{_ICON[event.severity]} {event.text}"
        silent = event.severity < Severity.WARNING
        if event.snapshot is None:
            self._request(
                "POST",
                f"{self._base}/sendMessage",
                json={
                    "chat_id": self._chat_id,
                    "text": _truncate(text, _MAX_TEXT),
                    "disable_notification": silent,
                },
            )
            return
        self._request(
            "POST",
            f"{self._base}/sendPhoto",
            data={
                "chat_id": self._chat_id,
                "caption": _truncate(text, _MAX_CAPTION),
                "disable_notification": str(silent).lower(),
            },
            files={"photo": ("snapshot.jpg", event.snapshot, "image/jpeg")},
        )
