"""Debounced "someone is really moving" tracking (private helper module)."""

from ipcam.annotations import MOTION
from ipcam.frames import Frame


class SustainedMotion:
    """True once motion has lasted *min_seconds*, tolerating short gaps.

    At a few analysed frames per second, real movement often has single
    still frames in between; gaps up to *gap_seconds* do not restart the
    count. Brief flickers (shorter than *min_seconds*) never count.
    """

    def __init__(self, min_seconds: float, gap_seconds: float = 2.0) -> None:
        """Configure the debounce."""
        if min_seconds < 0 or gap_seconds < 0:
            msg = "min_seconds and gap_seconds must be >= 0"
            raise ValueError(msg)
        self.min_seconds = min_seconds
        self.gap_seconds = gap_seconds
        self._started: float | None = None
        self._last_motion: float | None = None

    def update(self, frame: Frame) -> bool:
        """Feed one analysed frame (with ``MOTION``); return whether motion is sustained."""
        now = frame.monotonic
        if frame[MOTION].moving:
            if self._last_motion is None or now - self._last_motion > self.gap_seconds:
                self._started = now
            self._last_motion = now
        elif self._last_motion is not None and now - self._last_motion > self.gap_seconds:
            self._started = self._last_motion = None
        return self._started is not None and now - self._started >= self.min_seconds
