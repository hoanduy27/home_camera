"""Daily time windows such as ``"07:00-22:00"``, in household local time."""

import re
from dataclasses import dataclass
from datetime import datetime, time

_WINDOW = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$")
_ALWAYS = {"always", "00:00-24:00"}


@dataclass(frozen=True, slots=True)
class DailyWindow:
    """A daily window in local time; may wrap midnight (``"22:00-06:00"``)."""

    start: time
    end: time
    always: bool = False

    @classmethod
    def parse(cls, text: str) -> "DailyWindow":
        """Parse ``"HH:MM-HH:MM"`` or ``"always"``."""
        if text.strip().lower() in _ALWAYS:
            return cls(time(0), time(0), always=True)
        m = _WINDOW.match(text)
        if not m:
            msg = f"invalid time window {text!r} (expected 'HH:MM-HH:MM' or 'always')"
            raise ValueError(msg)
        h1, m1, h2, m2 = (int(g) for g in m.groups())
        try:
            start, end = time(h1, m1), time(h2, m2)
        except ValueError:
            msg = f"invalid time in window {text!r}"
            raise ValueError(msg) from None
        if start == end:
            msg = f"empty time window {text!r} (use 'always' for the whole day)"
            raise ValueError(msg)
        return cls(start, end)

    def __contains__(self, moment: datetime) -> bool:
        """Whether *moment* (already in local time) falls inside the window."""
        if self.always:
            return True
        t = moment.timetz().replace(tzinfo=None)
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end  # wraps midnight

    def __str__(self) -> str:
        """Render as ``HH:MM-HH:MM``."""
        return "always" if self.always else f"{self.start:%H:%M}-{self.end:%H:%M}"
