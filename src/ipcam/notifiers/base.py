"""Notifier interface, registry and shared HTTP plumbing."""

from abc import ABC, abstractmethod
from typing import Any

import httpx

from ipcam.events import Event
from ipcam.registry import Registry

DEFAULT_TIMEOUT_S = 10.0


class NotificationError(Exception):
    """Delivery failed.

    Messages must never contain URLs, tokens or other secrets: they are logged
    and shown to users.
    """

    def __init__(self, message: str, *, retryable: bool) -> None:
        """Create the error; *retryable* tells the dispatcher whether to try again."""
        super().__init__(message)
        self.retryable = retryable


class Notifier(ABC):
    """Delivers events to people or systems."""

    @abstractmethod
    def send(self, event: Event) -> None:
        """Deliver *event* or raise :class:`NotificationError`."""

    def close(self) -> None:  # noqa: B027 - optional hook, deliberately a no-op
        """Release resources. Safe to call more than once."""


notifiers: Registry[Notifier] = Registry(
    "notifier",
    group="ipcam.notifiers",
    builtins=(
        "ipcam.notifiers.log",
        "ipcam.notifiers.ntfy",
        "ipcam.notifiers.homeassistant",
        "ipcam.notifiers.telegram",
    ),
)


class HttpNotifier(Notifier):
    """Base for notifiers that talk HTTP.

    Errors are translated to :class:`NotificationError` *without* the request
    URL, because notifier URLs routinely embed tokens.
    """

    service = "http"

    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT_S,
        client: httpx.Client | None = None,
    ) -> None:
        """Use *client* if given (tests), else own a client with *timeout*."""
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def close(self) -> None:
        """Close the HTTP client if this notifier created it."""
        if self._owns_client:
            self._client.close()

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:  # noqa: ANN401 - forwarded to httpx
        try:
            response = self._client.request(method, url, **kwargs)
        except httpx.TimeoutException:
            msg = f"{self.service}: request timed out"
            raise NotificationError(msg, retryable=True) from None
        except httpx.HTTPError as exc:
            msg = f"{self.service}: network error ({type(exc).__name__})"
            raise NotificationError(msg, retryable=True) from None
        status = response.status_code
        if status == httpx.codes.TOO_MANY_REQUESTS or status >= httpx.codes.INTERNAL_SERVER_ERROR:
            msg = f"{self.service}: HTTP {status}"
            raise NotificationError(msg, retryable=True)
        if response.is_error:
            msg = f"{self.service}: HTTP {status}"
            raise NotificationError(msg, retryable=False)
        return response
