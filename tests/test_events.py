from datetime import UTC, datetime, timedelta, timezone

import pytest

from conftest import make_event
from ipcam.events import EVENT_SCHEMA, Severity


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("warning", Severity.WARNING),
        (" CRITICAL ", Severity.CRITICAL),
        ("Info", Severity.INFO),
        (30, Severity.WARNING),
        (Severity.CRITICAL, Severity.CRITICAL),
    ],
)
def test_severity_parse(raw, expected):
    assert Severity.parse(raw) is expected


@pytest.mark.parametrize("raw", ["loud", 31, True, None, 2.5])
def test_severity_parse_rejects(raw):
    with pytest.raises(ValueError, match="expected one of: info, warning, critical"):
        Severity.parse(raw)


def test_severity_is_ordered_and_prints_lowercase():
    assert Severity.INFO < Severity.WARNING < Severity.CRITICAL
    assert str(Severity.WARNING) == "warning"


def test_event_key():
    assert make_event().key == ("living_room", "fall_detection", "fall.confirmed", None)
    assert make_event(subject="track:7").key[3] == "track:7"


def test_subject_is_optional_in_json():
    assert "subject" not in make_event().to_dict()
    assert make_event(subject="track:7").to_dict()["subject"] == "track:7"
    with pytest.raises(ValueError, match="subject"):
        make_event(subject="")


def test_event_ids_are_unique():
    assert make_event().id != make_event().id


def test_event_text_with_and_without_message():
    assert make_event().text == "Fall detected"
    assert make_event(message="Living room").text == "Fall detected\nLiving room"


@pytest.mark.parametrize("field", ["camera", "plugin", "type", "title"])
def test_event_rejects_empty_required_fields(field):
    with pytest.raises(ValueError, match=f"Event.{field}"):
        make_event(**{field: ""})


def test_event_rejects_naive_time():
    with pytest.raises(ValueError, match="timezone-aware"):
        make_event(time=datetime(2026, 1, 1, 12, 0))  # noqa: DTZ001 - testing the guard


def test_to_dict_matches_v1_schema():
    event = make_event(
        time=datetime(2026, 11, 29, 14, 12, 3, tzinfo=timezone(timedelta(hours=7))),
        message="Down for 30 s",
        data={"down_seconds": 30},
        snapshot=b"\xff\xd8jpeg",
        id="abc",
    )
    assert event.to_dict() == {
        "schema": EVENT_SCHEMA,
        "id": "abc",
        "time": "2026-11-29T07:12:03Z",
        "camera": "living_room",
        "plugin": "fall_detection",
        "type": "fall.confirmed",
        "severity": "critical",
        "title": "Fall detected",
        "message": "Down for 30 s",
        "data": {"down_seconds": 30},
        "has_snapshot": True,
    }


def test_to_dict_without_snapshot():
    assert make_event().to_dict()["has_snapshot"] is False


def test_default_time_is_utc_now():
    before = datetime.now(UTC)
    event = make_event()
    assert before <= event.time <= datetime.now(UTC)


def test_snapshot_bytes_not_in_repr():
    assert "jpeg" not in repr(make_event(snapshot=b"jpeg-bytes"))
