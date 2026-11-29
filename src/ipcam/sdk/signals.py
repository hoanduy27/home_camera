"""Debounced boolean signals ("moving", "person present", ...)."""

DEFAULT_GAP_S = 2.0
"""Default tolerance for short false readings inside a sustained signal."""


class SustainedSignal:
    """True once a boolean signal has held for *min_seconds*, tolerating short gaps.

    At a few analysed frames per second, real movement (or detection) often has
    single false readings in between; gaps up to *gap_seconds* do not restart
    the count. Brief flickers (shorter than *min_seconds*) never count.

    Feed it monotonic seconds from the frame, never the wall clock::

        moving = SustainedSignal(min_seconds=5)
        if moving.update(frame.monotonic, frame[MOTION].moving):
            ...
    """

    def __init__(self, min_seconds: float, gap_seconds: float = DEFAULT_GAP_S) -> None:
        """Configure the debounce.

        Raises:
            ValueError: If either duration is negative.
        """
        if min_seconds < 0 or gap_seconds < 0:
            msg = "min_seconds and gap_seconds must be >= 0"
            raise ValueError(msg)
        self.min_seconds = min_seconds
        self.gap_seconds = gap_seconds
        self._started: float | None = None
        self._last_true: float | None = None

    def update(self, now: float, value: bool) -> bool:  # noqa: FBT001 - the signal itself
        """Feed one reading at monotonic second *now*; return whether it is sustained."""
        if value:
            if self._last_true is None or now - self._last_true > self.gap_seconds:
                self._started = now
            self._last_true = now
        elif self._last_true is not None and now - self._last_true > self.gap_seconds:
            self._started = self._last_true = None
        return self._started is not None and now - self._started >= self.min_seconds

    def reset(self) -> None:
        """Forget the current run."""
        self._started = self._last_true = None
