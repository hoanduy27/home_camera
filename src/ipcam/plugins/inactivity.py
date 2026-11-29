"""``inactivity``: alert when nobody has moved for a while during active hours."""

from ipcam.sdk import (
    DailyWindow,
    Event,
    Frame,
    Plugin,
    PluginContext,
    Severity,
    SustainedSignal,
    plugins,
)
from ipcam.sdk.annotations import MOTION


@plugins.register("inactivity")
class Inactivity(Plugin):
    """Count idle time only inside *active_hours*; alert after *minutes*.

    - The count restarts at the start of each active period, so sleeping
      through the night never causes a morning alert; not getting up does.
    - Time with no frames (camera or stream down) is not counted beyond
      *max_gap_s*; the heartbeat reports outages instead.
    - After an alert, the first sustained motion emits ``inactivity.cleared``.
    - With *repeat_minutes*, the alert repeats while inactivity continues.
    """

    requires = (MOTION,)

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: PluginContext,
        *,
        minutes: float = 30.0,
        active_hours: str = "07:00-22:00",
        min_motion_s: float = 2.0,
        max_gap_s: float = 30.0,
        repeat_minutes: float | None = None,
    ) -> None:
        """Configure the thresholds (see class docstring)."""
        super().__init__(context)
        if minutes <= 0 or max_gap_s <= 0 or (repeat_minutes is not None and repeat_minutes <= 0):
            msg = "minutes, max_gap_s and repeat_minutes must be > 0"
            raise ValueError(msg)
        if min_motion_s < 0:
            msg = "min_motion_s must be >= 0"
            raise ValueError(msg)
        self.limit_s = minutes * 60
        self.repeat_s = repeat_minutes * 60 if repeat_minutes else None
        try:
            self.active_hours = DailyWindow.parse(active_hours)
        except ValueError as exc:
            msg = f"active_hours: {exc}"
            raise ValueError(msg) from None
        self.max_gap_s = max_gap_s
        self._motion = SustainedSignal(min_motion_s)
        self.idle_s = 0.0
        self._last_mono: float | None = None
        self._was_active = False
        self._alerted_at_idle: float | None = None

    def process(self, frame: Frame) -> list[Event]:
        """See :meth:`Plugin.process`."""
        moving = self._motion.update(frame.monotonic, frame[MOTION].moving)
        local = frame.time.astimezone(self.context.tz)
        active = local in self.active_hours
        dt = 0.0
        if self._last_mono is not None:
            gap = frame.monotonic - self._last_mono
            dt = gap if 0 < gap <= self.max_gap_s else 0.0
        self._last_mono = frame.monotonic
        if active and not self._was_active:
            # A new active period starts from zero; the interval since the previous
            # frame lies (partly) outside active hours, so it doesn't count either.
            self.idle_s = 0.0
            dt = 0.0
        self._was_active = active

        if moving:
            idle_min = self.idle_s / 60
            self.idle_s = 0.0
            if self._alerted_at_idle is not None:
                self._alerted_at_idle = None
                return [
                    self.event(
                        frame,
                        "inactivity.cleared",
                        Severity.INFO,
                        f"Movement again: {self.context.camera_name}",
                        message=f"Movement after {idle_min:.0f} min without activity.",
                        data={"idle_minutes": round(idle_min, 1)},
                    )
                ]
            return []

        if not active:
            return []
        self.idle_s += dt
        due = (self._alerted_at_idle is None and self.idle_s >= self.limit_s) or (
            self._alerted_at_idle is not None
            and self.repeat_s is not None
            and self.idle_s - self._alerted_at_idle >= self.repeat_s
        )
        if not due:
            return []
        self._alerted_at_idle = self.idle_s
        idle_min = self.idle_s / 60
        return [
            self.event(
                frame,
                "inactivity.alert",
                Severity.WARNING,
                f"No movement for {idle_min:.0f} min: {self.context.camera_name}",
                message=f"Active hours {self.active_hours}. Please check on them.",
                data={"idle_minutes": round(idle_min, 1)},
            )
        ]
