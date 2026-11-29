"""``night_wander``: tell the family when someone is up and about at night."""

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


@plugins.register("night_wander")
class NightWander(Plugin):
    """Emit ``night_wander.detected`` on sustained motion inside the night *window*.

    One event per run of movement: the plugin re-arms once motion has stopped.
    Motion outside the window is ignored.
    """

    requires = (MOTION,)

    def __init__(
        self,
        context: PluginContext,
        *,
        window: str = "23:00-05:00",
        min_motion_s: float = 10.0,
    ) -> None:
        """Report motion lasting *min_motion_s* within *window* (household local time)."""
        super().__init__(context)
        if min_motion_s < 0:
            msg = "min_motion_s must be >= 0"
            raise ValueError(msg)
        try:
            self.window = DailyWindow.parse(window)
        except ValueError as exc:
            msg = f"window: {exc}"
            raise ValueError(msg) from None
        self._moving = SustainedSignal(min_motion_s)
        self._reported = False

    def process(self, frame: Frame) -> list[Event]:
        """See :meth:`ipcam.sdk.Plugin.process`. Time comes from the frame."""
        sustained = self._moving.update(frame.monotonic, frame[MOTION].moving)
        local = frame.time.astimezone(self.context.tz)
        if not sustained:
            self._reported = False
            return []
        if self._reported or local not in self.window:
            return []
        self._reported = True
        return [
            self.event(
                frame,
                "night_wander.detected",
                Severity.INFO,
                f"Up at night: {self.context.camera_name}",
                message=f"Movement at {local:%H:%M}.",
                data={"local_time": local.isoformat()},
            )
        ]
