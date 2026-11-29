"""``first_activity``: tell the family when someone is up and moving each day."""

from typing import TYPE_CHECKING

from ipcam.annotations import MOTION
from ipcam.events import Event, Severity
from ipcam.frames import Frame
from ipcam.plugins._motion import SustainedMotion
from ipcam.plugins._schedule import DailyWindow
from ipcam.plugins.base import Plugin, PluginContext, plugins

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
        self.window = DailyWindow.parse(window)
        self._motion = SustainedMotion(min_motion_s)
        self._reported_on: date | None = None

    def process(self, frame: Frame) -> list[Event]:
        """See :meth:`Plugin.process`."""
        sustained = self._motion.update(frame)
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
