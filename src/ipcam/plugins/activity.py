"""``first_activity``: tell the family when someone is up and moving each day."""

from typing import TYPE_CHECKING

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

if TYPE_CHECKING:
    from datetime import date


@plugins.register("first_activity")
class FirstActivity(Plugin):
    """Emit ``activity.first_of_day`` on the first sustained motion inside *window*.

    Only one event per local day. Outside the window nothing is reported, so a
    night-time trip to the kitchen is not mistaken for getting up.
    """

    requires = (MOTION,)

    def __init__(
        self,
        context: PluginContext,
        *,
        window: str = "05:00-12:00",
        min_motion_s: float = 5.0,
    ) -> None:
        """Report the first motion lasting *min_motion_s* within *window* (local time)."""
        super().__init__(context)
        if min_motion_s < 0:
            msg = "min_motion_s must be >= 0"
            raise ValueError(msg)
        try:
            self.window = DailyWindow.parse(window)
        except ValueError as exc:
            msg = f"window: {exc}"
            raise ValueError(msg) from None
        self._motion = SustainedSignal(min_motion_s)
        self._reported_on: date | None = None

    def process(self, frame: Frame) -> list[Event]:
        """See :meth:`Plugin.process`."""
        sustained = self._motion.update(frame.monotonic, frame[MOTION].moving)
        local = frame.time.astimezone(self.context.tz)
        if not sustained or local not in self.window or self._reported_on == local.date():
            return []
        self._reported_on = local.date()
        return [
            self.event(
                frame,
                "activity.first_of_day",
                Severity.INFO,
                f"Up and moving: {self.context.camera_name}",
                message=f"First activity today at {local:%H:%M}.",
                data={"local_time": local.isoformat()},
            )
        ]
