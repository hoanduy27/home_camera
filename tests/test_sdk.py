from datetime import UTC, datetime, timedelta, timezone

import pytest

import ipcam.sdk
from ipcam.sdk import DailyWindow, SustainedSignal


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 29, hour, minute, tzinfo=timezone(timedelta(hours=7)))


# ---------------------------------------------------------------- DailyWindow


@pytest.mark.parametrize(
    ("moment", "inside"),
    [(at(7), True), (at(21, 59), True), (at(22), False), (at(6, 59), False), (at(12), True)],
)
def test_daytime_window(moment, inside):
    assert (moment in DailyWindow.parse("07:00-22:00")) is inside


@pytest.mark.parametrize(
    ("moment", "inside"),
    [(at(22), True), (at(23, 30), True), (at(5, 59), True), (at(6), False), (at(12), False)],
)
def test_window_wrapping_midnight(moment, inside):
    assert (moment in DailyWindow.parse("22:00-06:00")) is inside


@pytest.mark.parametrize("text", ["always", "ALWAYS", " 00:00-24:00 "])
def test_always(text):
    window = DailyWindow.parse(text)
    assert at(3) in window
    assert str(window) == "always"


def test_whitespace_and_single_digit_hours():
    window = DailyWindow.parse(" 7:30 - 9:00 ")
    assert at(8) in window
    assert str(window) == "07:30-09:00"


def test_uses_the_moments_own_local_time():
    window = DailyWindow.parse("07:00-22:00")
    assert datetime(2026, 11, 29, 1, 0, tzinfo=UTC) not in window  # 01:00 UTC
    assert (
        datetime(2026, 11, 29, 1, 0, tzinfo=UTC).astimezone(timezone(timedelta(hours=7))) in window
    )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("7-22", "invalid time window"),
        ("morning", "invalid time window"),
        ("25:00-26:00", "invalid time"),
        ("07:60-08:00", "invalid time"),
        ("07:00-07:00", "empty time window"),
    ],
)
def test_invalid_windows(text, message):
    with pytest.raises(ValueError, match=message):
        DailyWindow.parse(text)


# ---------------------------------------------------------------- SustainedSignal


def feed(tracker: SustainedSignal, *steps: tuple[float, bool]) -> list[bool]:
    return [tracker.update(mono, value) for mono, value in steps]


def test_needs_motion_for_min_seconds():
    tracker = SustainedSignal(min_seconds=3)
    assert feed(tracker, (0, True), (1, True), (2, True), (3, True)) == [False, False, False, True]


def test_brief_flicker_never_counts():
    tracker = SustainedSignal(min_seconds=3, gap_seconds=1)
    assert not any(feed(tracker, (0, True), (0.5, True), (5, False), (10, True), (10.5, True)))


def test_short_still_gaps_do_not_restart():
    tracker = SustainedSignal(min_seconds=3, gap_seconds=2)
    assert feed(tracker, (0, True), (1.5, False), (2, True), (3, True)) == [False] * 3 + [True]


def test_long_gap_restarts_the_count():
    tracker = SustainedSignal(min_seconds=3, gap_seconds=2)
    results = feed(tracker, (0, True), (2, True), (5, False), (6, True), (8, True), (9, True))
    assert results == [False, False, False, False, False, True]


def test_stays_sustained_through_short_gap_then_drops():
    tracker = SustainedSignal(min_seconds=1, gap_seconds=2)
    assert feed(tracker, (0, True), (1, True), (2, False), (4, False)) == [False, True, True, False]


def test_zero_min_seconds_is_immediate():
    assert feed(SustainedSignal(min_seconds=0), (0, True)) == [True]


@pytest.mark.parametrize("kwargs", [{"min_seconds": -1}, {"min_seconds": 1, "gap_seconds": -1}])
def test_rejects_negative_durations(kwargs):
    with pytest.raises(ValueError, match=">= 0"):
        SustainedSignal(**kwargs)


def test_reset_forgets_the_run():
    tracker = SustainedSignal(min_seconds=1)
    feed(tracker, (0, True))
    tracker.reset()
    assert feed(tracker, (1, True)) == [False]


def test_sdk_exports_resolve():
    for name in ipcam.sdk.__all__:
        assert getattr(ipcam.sdk, name) is not None
    assert ipcam.sdk.annotations.MOTION.name == "motion"
