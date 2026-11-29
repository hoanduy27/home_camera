"""MediaMTX gateway: RTSP URLs per camera path, readiness from the control API."""

import logging

import httpx

from ipcam.gateways.base import MediaGateway, gateways, with_credentials

logger = logging.getLogger(__name__)


@gateways.register("mediamtx")
class MediaMTXGateway(MediaGateway):
    """Read ``<url>/<camera>`` from MediaMTX; ask its API whether a path is available."""

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        *,
        url: str = "rtsp://mediamtx:8554",
        api: str | None = "http://mediamtx:9997",
        username: str | None = None,
        password: str | None = None,
        timeout: float = 5.0,
        client: httpx.Client | None = None,
    ) -> None:
        """Configure the gateway; *username*/*password* is the read account."""
        self._url = url.rstrip("/")
        self._api = api.rstrip("/") if api else None
        self._username = username
        self._password = password
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    def stream_url(self, camera: str) -> str:
        """Return the authenticated RTSP URL of *camera*'s path."""
        return with_credentials(f"{self._url}/{camera}", self._username, self._password)

    def is_ready(self, camera: str) -> bool | None:
        """Ask the control API; ``None`` if the API is disabled or unreachable."""
        if self._api is None:
            return None
        auth = (self._username, self._password or "") if self._username else None
        try:
            response = self._client.get(f"{self._api}/v3/paths/get/{camera}", auth=auth)
        except httpx.HTTPError as exc:
            logger.debug("gateway API unreachable: %s", type(exc).__name__)
            return None
        if response.status_code == httpx.codes.NOT_FOUND:
            return False
        if response.is_error:
            logger.debug("gateway API returned HTTP %d", response.status_code)
            return None
        body = response.json()
        # `available` means frames are flowing; `online` stays true for unreachable
        # pull sources and `ready` is deprecated.
        return bool(body.get("available", body.get("ready", False)))

    def close(self) -> None:
        """Close the HTTP client if owned."""
        if self._owns_client:
            self._client.close()
