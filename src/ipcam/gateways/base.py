"""Media gateway interface and registry; see docs/architecture/ingest/media-gateway.md."""

import urllib.parse
from abc import ABC, abstractmethod

from ipcam.registry import Registry


class MediaGateway(ABC):
    """Where cameras' streams are read from (MediaMTX, go2rtc, ...)."""

    @abstractmethod
    def stream_url(self, camera: str) -> str:
        """Return the URL a source opens for *camera* (may embed read credentials)."""

    def is_ready(self, camera: str) -> bool | None:  # noqa: ARG002 - default for gateways without an API
        """Whether *camera* is currently delivering video; ``None`` if unknown."""
        return None

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release resources."""


gateways: Registry[MediaGateway] = Registry(
    "gateway", package="ipcam.gateways", group="ipcam.gateways"
)


def with_credentials(url: str, username: str | None, password: str | None) -> str:
    """Insert URL-encoded *username*/*password* into *url*'s authority."""
    if not username:
        return url
    parts = urllib.parse.urlsplit(url)
    userinfo = urllib.parse.quote(username, safe="")
    if password:
        userinfo += ":" + urllib.parse.quote(password, safe="")
    host = parts.netloc.rpartition("@")[2]
    return urllib.parse.urlunsplit(parts._replace(netloc=f"{userinfo}@{host}"))
