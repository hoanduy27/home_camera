"""Dead-man's switch: ping Healthchecks.io-style URLs while cameras deliver frames.

Healthy → ``POST <url>``. Any camera stale (no analysed frame for
``max_frame_age_s``) or failing analysis (a detector or plugin failing on
every frame for longer than ``max_frame_age_s``, so alerts would silently
never fire) → ``POST <url>/fail`` with the reason, which alerts
immediately (after an initial grace period of ``max_frame_age_s`` so cameras
can connect). If ipcam, the server, power or internet die, pings stop and the
service alerts after its grace period.
"""

import logging
import threading
import time
from collections.abc import Callable, Sequence

import httpx

from ipcam.pipeline import CameraStatus

logger = logging.getLogger(__name__)


class Heartbeat:
    """Periodic health ping; the ping URL is a secret and is never logged."""

    def __init__(  # noqa: PLR0913 - keyword-only wiring/options
        self,
        *,
        url: str,
        statuses: Callable[[], Sequence[CameraStatus]],
        interval_s: float = 60.0,
        max_frame_age_s: float = 60.0,
        timeout: float = 10.0,
        client: httpx.Client | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """Ping *url* every *interval_s* based on *statuses*."""
        if interval_s <= 0 or max_frame_age_s <= 0:
            msg = "interval_s and max_frame_age_s must be > 0"
            raise ValueError(msg)
        self._url = url.rstrip("/")
        self._statuses = statuses
        self.interval_s = interval_s
        self.max_frame_age_s = max_frame_age_s
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)
        self._monotonic = monotonic
        self._started = monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check(self) -> tuple[bool, str]:
        """Return ``(healthy, message)`` for the current camera statuses."""
        statuses = list(self._statuses())
        if not statuses:
            return False, "no cameras configured"
        now = self._monotonic()
        stale, failing = [], []
        for s in statuses:
            age = s.frame_age(now)
            failing_s = s.failing_for(now)
            if age is None or age > self.max_frame_age_s:
                when = "never" if age is None else f"{age:.0f}s ago"
                stale.append(f"{s.camera} (last frame: {when}; {s.last_error or 'no error'})")
            elif failing_s is not None and failing_s > self.max_frame_age_s:
                failing.append(
                    f"camera {s.camera}: analysis failing for {failing_s:.0f}s: {s.last_error}"
                )
        problems = ([f"stale cameras: {'; '.join(stale)}"] if stale else []) + failing
        if problems:
            return False, "; ".join(problems)
        return True, f"{len(statuses)} camera(s) delivering frames"

    def beat(self) -> bool:
        """Send one ping; return whether the service accepted it."""
        healthy, message = self.check()
        if not healthy and self._monotonic() - self._started < self.max_frame_age_s:
            logger.debug("heartbeat: still starting up (%s)", message)
            return False  # give cameras time to connect before reporting failure
        target = self._url if healthy else f"{self._url}/fail"
        try:
            response = self._client.post(target, content=message.encode())
        except httpx.HTTPError as exc:
            logger.warning("heartbeat ping failed: %s", type(exc).__name__)
            return False
        if response.is_error:
            logger.warning("heartbeat ping rejected: HTTP %d", response.status_code)
            return False
        if not healthy:
            logger.warning("heartbeat reported failure: %s", message)
        return True

    def run(self) -> None:
        """Ping until stopped."""
        while not self._stop.is_set():
            self.beat()
            self._stop.wait(self.interval_s)

    def start(self) -> None:
        """Start pinging in a background thread."""
        self._thread = threading.Thread(target=self.run, name="heartbeat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop pinging and release the client."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
        if self._owns_client:
            self._client.close()
