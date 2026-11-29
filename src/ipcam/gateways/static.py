"""Gateway that maps cameras to fixed URLs (direct camera access, tests, files)."""

from collections.abc import Mapping

from ipcam.gateways.base import MediaGateway, gateways


@gateways.register("static")
class StaticGateway(MediaGateway):
    """Return the configured URL per camera; readiness is unknown."""

    def __init__(self, *, urls: Mapping[str, str]) -> None:
        """Map camera ids to stream URLs or file paths."""
        self._urls = dict(urls)

    def stream_url(self, camera: str) -> str:
        """Return the URL configured for *camera*."""
        try:
            return self._urls[camera]
        except KeyError:
            msg = f"no URL configured for camera {camera!r} in the static gateway"
            raise ValueError(msg) from None
