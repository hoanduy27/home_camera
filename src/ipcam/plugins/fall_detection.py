"""``fall_detection``: alert the family when someone falls and stays down."""

from ipcam.plugins._fall import FallAnalyzer, FallKind
from ipcam.sdk import Event, Frame, Plugin, PluginContext, Severity, plugins
from ipcam.sdk.annotations import TRACKS

_EVENTS = {
    FallKind.SUSPECTED: ("fall.suspected", Severity.WARNING, "Possible fall"),
    FallKind.CONFIRMED: ("fall.confirmed", Severity.CRITICAL, "Fall: still down"),
    FallKind.RECOVERED: ("fall.recovered", Severity.INFO, "Up again after a fall"),
}
"""Event type, severity and title prefix per state change."""


@plugins.register("fall_detection")
class FallDetection(Plugin):
    """Thin wrapper around the pure :class:`~ipcam.plugins._fall.FallAnalyzer`.

    Emits ``fall.suspected`` (warning), ``fall.confirmed`` (critical) and
    ``fall.recovered`` (info), each with the ``track_id`` and a snapshot. The
    event ``subject`` is ``track:<id>``, so cooldowns are per person.
    Video fall detection is a supplement, not a medical device.
    """

    requires = (TRACKS,)

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: PluginContext,
        *,
        confirm_s: float = 10.0,
        recover_s: float = 3.0,
        drop_fraction: float = 0.3,
        drop_window_s: float = 1.5,
        posture_window_s: float = 3.0,
        lying_angle_deg: float = 60.0,
        upright_angle_deg: float = 30.0,
        lying_aspect: float = 1.0,
        keypoint_min_score: float = 0.3,
    ) -> None:
        """Options are the analyser's (see :class:`~ipcam.plugins._fall.FallAnalyzer`)."""
        super().__init__(context)
        self.analyzer = FallAnalyzer(
            confirm_s=confirm_s,
            recover_s=recover_s,
            drop_fraction=drop_fraction,
            drop_window_s=drop_window_s,
            posture_window_s=posture_window_s,
            lying_angle_deg=lying_angle_deg,
            upright_angle_deg=upright_angle_deg,
            lying_aspect=lying_aspect,
            keypoint_min_score=keypoint_min_score,
        )

    def process(self, frame: Frame) -> list[Event]:
        """See :meth:`ipcam.sdk.Plugin.process`."""
        events = []
        for change in self.analyzer.update(frame.monotonic, frame[TRACKS]):
            type_, severity, title = _EVENTS[change.kind]
            local = frame.time.astimezone(self.context.tz)
            message = (
                f"Down for {change.down_s:.0f} s (person {change.track_id}), at {local:%H:%M}."
                if change.kind is FallKind.CONFIRMED
                else f"Person {change.track_id} at {local:%H:%M}."
            )
            events.append(
                self.event(
                    frame,
                    type_,
                    severity,
                    f"{title}: {self.context.camera_name}",
                    message=message,
                    data={"track_id": change.track_id, "down_s": round(change.down_s, 1)},
                    subject=f"track:{change.track_id}",
                )
            )
        return events
