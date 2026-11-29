from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from conftest import make_frame
from ipcam import testing
from ipcam.annotations import MOTION, Motion
from ipcam.events import Event, Severity
from ipcam.frames import Frame
from ipcam.plugins import Plugin, PluginContext, plugins
from ipcam.plugins.activity import FirstActivity
from ipcam.plugins.inactivity import Inactivity

UTC_ZONE = ZoneInfo("UTC")
DAY = datetime(2026, 11, 29, tzinfo=UTC)


def ctx(name: str, tz: ZoneInfo = UTC_ZONE) -> PluginContext:
    return PluginContext(camera="livingroom", camera_name="Living room", name=name, tz=tz)


def run(
    plugin: Plugin,
    start: datetime,
    seconds: Iterable[float],
    moving: Callable[[float], bool] = lambda _: False,
    mono_offset: float = 0.0,
) -> list[tuple[float, Event]]:
    """Feed one frame per entry of *seconds* (relative to *start*); return (second, event)."""
    out = []
    for s in seconds:
        frame = make_frame(mono_offset + s, moving=moving(s), time=start + timedelta(seconds=s))
        out.extend((s, e) for e in plugin.process(frame))
    return out


def at(hour: int, minute: int = 0, day: int = 0) -> datetime:
    return DAY + timedelta(days=day, hours=hour, minutes=minute)


def test_plugins_are_registered():
    assert {"first_activity", "inactivity"} <= set(plugins.names())


def test_base_event_without_snapshot():
    class Probe(Plugin):
        def process(self, frame: Frame) -> list[Event]:
            return [self.event(frame, "probe.x", Severity.INFO, "t", snapshot=False)]

    (event,) = Probe(ctx("probe")).process(make_frame())
    assert event.snapshot is None
    assert (event.camera, event.plugin, event.type) == ("livingroom", "probe", "probe.x")


# ---------------------------------------------------------------- first_activity


def test_first_activity_reports_once_per_day_with_snapshot():
    plugin = FirstActivity(ctx("first_activity"), min_motion_s=3)
    events = run(plugin, at(7), range(20), moving=lambda s: s >= 5)
    assert len(events) == 1
    second, event = events[0]
    assert second == 8  # motion from 5 s, sustained after 3 s
    assert event.type == "activity.first_of_day"
    assert event.severity is Severity.INFO
    assert event.title == "Up and moving: Living room"
    assert event.snapshot is not None
    assert event.snapshot.startswith(b"\xff\xd8")
    assert event.data["local_time"].startswith("2026-11-29T07:00:08")
    assert event.time == at(7) + timedelta(seconds=8)


def test_first_activity_reports_again_the_next_day():
    plugin = FirstActivity(ctx("first_activity"), min_motion_s=1)
    first = run(plugin, at(7), range(5), moving=lambda _: True)
    same_day = run(plugin, at(9), range(5), moving=lambda _: True, mono_offset=10_000)
    next_day = run(plugin, at(7, day=1), range(5), moving=lambda _: True, mono_offset=100_000)
    assert (len(first), len(same_day), len(next_day)) == (1, 0, 1)


def test_first_activity_ignores_motion_outside_window():
    plugin = FirstActivity(ctx("first_activity"), window="05:00-12:00", min_motion_s=1)
    assert run(plugin, at(2), range(10), moving=lambda _: True) == []  # night-time
    assert len(run(plugin, at(6), range(5), moving=lambda _: True, mono_offset=20_000)) == 1


def test_first_activity_ignores_brief_motion():
    plugin = FirstActivity(ctx("first_activity"), min_motion_s=5)
    flicker = run(plugin, at(7), range(60), moving=lambda s: s % 10 == 0)  # 1 frame in 10
    assert flicker == []


def test_first_activity_uses_household_timezone():
    bangkok = ZoneInfo("Asia/Bangkok")  # UTC+7
    plugin = FirstActivity(ctx("first_activity", bangkok), window="05:00-12:00", min_motion_s=1)
    # 23:00 UTC = 06:00 the next day in Bangkok: inside the morning window there.
    (_, event), *_ = run(plugin, at(23), range(5), moving=lambda _: True)
    assert "06:00" in event.message


def test_first_activity_rejects_bad_window():
    with pytest.raises(ValueError, match="invalid time window"):
        FirstActivity(ctx("first_activity"), window="mornings")


# ---------------------------------------------------------------- inactivity


def inactivity(**kwargs) -> Inactivity:
    options = {"minutes": 1, "active_hours": "07:00-22:00", "min_motion_s": 1} | kwargs
    return Inactivity(ctx("inactivity"), **options)


def test_alerts_after_minutes_without_motion():
    events = run(inactivity(), at(9), range(120))
    assert len(events) == 1
    second, event = events[0]
    assert second == 60
    assert event.type == "inactivity.alert"
    assert event.severity is Severity.WARNING
    assert event.title == "No movement for 1 min: Living room"
    assert "07:00-22:00" in event.message
    assert event.data == {"idle_minutes": 1.0}
    assert event.snapshot is not None


def test_motion_resets_the_count():
    events = run(inactivity(), at(9), range(150), moving=lambda s: 40 <= s <= 45)
    # motion is sustained from 41 s; count restarts there, so the alert is at 41 + 60 + ...
    (second, _), *_ = events
    assert second > 100


def test_brief_motion_does_not_reset_the_count():
    plugin = inactivity(min_motion_s=5)
    events = run(plugin, at(9), range(90), moving=lambda s: s == 30)
    assert [s for s, _ in events] == [60]


def test_cleared_after_alert_when_someone_moves():
    events = run(inactivity(), at(9), range(100), moving=lambda s: s >= 90)
    assert [e.type for _, e in events] == ["inactivity.alert", "inactivity.cleared"]
    second, cleared = events[1]
    assert second == 91  # sustained after 1 s of motion
    assert cleared.severity is Severity.INFO
    assert cleared.title == "Movement again: Living room"
    assert cleared.data["idle_minutes"] == pytest.approx(1.5, abs=0.1)


def test_no_cleared_event_without_prior_alert():
    events = run(inactivity(), at(9), range(30), moving=lambda s: s >= 20)
    assert events == []


def test_alert_fires_once_without_repeat():
    events = run(inactivity(), at(9), range(400))
    assert [s for s, _ in events] == [60]


def test_alert_repeats_with_repeat_minutes():
    events = run(inactivity(repeat_minutes=2), at(9), range(400))
    assert [s for s, _ in events] == [60, 180, 300]
    assert [e.data["idle_minutes"] for _, e in events] == [1.0, 3.0, 5.0]


def test_no_alert_outside_active_hours():
    plugin = inactivity(active_hours="07:00-22:00")
    assert run(plugin, at(23), range(0, 7200, 5)) == []  # two still hours at night


def test_new_active_period_restarts_the_count():
    """Evening idle time must not carry over to the morning."""
    plugin = inactivity(minutes=10, active_hours="07:00-22:00")
    # 21:55-22:00: 5 idle minutes in the evening.
    evening = run(plugin, at(21, 55), range(0, 300, 5))
    # Night until 07:00 (no counting), then a still morning.
    night = run(plugin, at(22), range(0, 9 * 3600, 30), mono_offset=300)
    morning = run(plugin, at(7, day=1), range(0, 900, 5), mono_offset=300 + 9 * 3600)
    assert evening == []
    assert night == []
    # Alert 10 min after 07:00, not 5 min (which would mean the evening carried over).
    assert [s for s, _ in morning] == [600]


def test_frame_gaps_beyond_max_gap_are_not_counted():
    plugin = inactivity(max_gap_s=30)
    seconds = [0, 10, 20, 500, 510, 520]  # a 480 s outage in the middle
    assert run(plugin, at(9), seconds) == []
    assert plugin.idle_s == pytest.approx(40)


def test_non_increasing_monotonic_time_is_ignored():
    plugin = inactivity()
    plugin.process(make_frame(100, time=at(9)))
    plugin.process(make_frame(90, time=at(9, 1)))  # clock went backwards
    assert plugin.idle_s == 0


@pytest.mark.parametrize(
    "kwargs", [{"minutes": 0}, {"max_gap_s": 0}, {"repeat_minutes": 0}, {"minutes": -5}]
)
def test_inactivity_rejects_non_positive_settings(kwargs):
    with pytest.raises(ValueError, match="must be > 0"):
        inactivity(**kwargs)


def test_inactivity_rejects_bad_active_hours():
    with pytest.raises(ValueError, match="invalid time window"):
        inactivity(active_hours="daytime")


# ---------------------------------------------------------------- contracts


def moving_frames(seconds: int, *, moving: bool) -> list:
    return [
        testing.make_frame(float(s), annotations={MOTION: Motion(float(moving), moving=moving)})
        for s in range(seconds)
    ]


class TestFirstActivityContract(testing.PluginContract):
    component = FirstActivity
    name = "first_activity"
    invalid_options = ({"window": "nope"}, {"min_motion_s": -1})

    def options(self):
        return {"window": "always", "min_motion_s": 1}

    def frames(self):
        return moving_frames(10, moving=True)  # emits activity.first_of_day

    def test_the_contract_frames_produce_an_event(self):
        assert any(events for _, events in self._run())


class TestInactivityContract(testing.PluginContract):
    component = Inactivity
    name = "inactivity"
    invalid_options = ({"minutes": 0}, {"min_motion_s": -1}, {"active_hours": "x"})

    def options(self):
        return {"minutes": 0.05, "active_hours": "always"}  # alert after 3 s

    def frames(self):
        return moving_frames(10, moving=False)

    def test_the_contract_frames_produce_an_event(self):
        assert any(events for _, events in self._run())


class TestDefaultFramesContract(testing.PluginContract):
    """The contract's own default frames work for a plugin requiring MOTION."""

    component = Inactivity
    name = "inactivity"
