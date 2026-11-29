"""Tests for the ``night_wander`` example plugin."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ipcam.sdk import Frame, PluginContext, plugins
from ipcam.sdk.annotations import MOTION, Motion
from ipcam.testing import PluginContract, make_frame

from ipcam_example_plugin.night_wander import NightWander

NIGHT = datetime(2026, 11, 30, 23, 30, tzinfo=UTC)
DAY = datetime(2026, 11, 30, 14, 0, tzinfo=UTC)


def walk(start: datetime, seconds: int, *, moving: bool = True) -> list[Frame]:
    """One frame per second of (non-)motion from *start*; monotonic time follows wall time."""
    motion = {MOTION: Motion(float(moving), moving=moving)}
    frames = []
    for second in range(seconds):
        moment = start + timedelta(seconds=second)
        mono = (moment - DAY).total_seconds()
        frames.append(make_frame(mono, time=moment, annotations=motion))
    return frames


class TestNightWanderContract(PluginContract):
    """The example passes the same contract as the built-ins."""

    component = NightWander
    name = "night_wander"
    invalid_options = ({"min_motion_s": -1}, {"window": "midnight"})

    def options(self) -> dict[str, object]:
        """Report quickly, all day, so the contract frames produce an event."""
        return {"window": "always", "min_motion_s": 1}

    def frames(self) -> Sequence[Frame]:
        """Ten seconds of motion."""
        return walk(NIGHT, 10)


def plugin() -> NightWander:
    """A plugin in UTC with the default window, reporting after 3 s."""
    context = PluginContext("hall", "Hall", "night_wander", tz=ZoneInfo("UTC"))
    return NightWander(context, min_motion_s=3)


def test_reports_sustained_motion_at_night_once_per_run() -> None:
    """One event per run of movement; the next run reports again."""
    wander = plugin()
    first = [e for f in walk(NIGHT, 20) for e in wander.process(f)]
    pause = walk(NIGHT + timedelta(minutes=1), 5, moving=False)
    still = [e for f in pause for e in wander.process(f)]
    again = [e for f in walk(NIGHT + timedelta(minutes=2), 10) for e in wander.process(f)]
    assert [e.type for e in first] == ["night_wander.detected"]
    assert first[0].title == "Up at night: Hall"
    assert not still
    assert len(again) == 1


def test_ignores_daytime_motion() -> None:
    """Moving about during the day is normal."""
    wander = plugin()
    assert not [e for f in walk(DAY, 20) for e in wander.process(f)]


def test_is_discovered_through_its_entry_point() -> None:
    """Installed, the package's entry point makes the plugin available by name."""
    assert "night_wander" in plugins.names()
    assert plugins.get("night_wander") is NightWander
