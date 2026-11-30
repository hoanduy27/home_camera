"""``ipcam replay``: real (tiny) clips through the configured pipeline, scored against labels."""

import io
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from ipcam.cli import main
from ipcam.config import ConfigError, parse_config
from ipcam.events import Event, Severity
from ipcam.replay import (
    Label,
    Labels,
    ReplayedEvent,
    Score,
    load_labels,
    replay_clip,
    score,
    score_runs,
    score_table,
)

FPS = 10
SHAPE = (48, 64, 3)
CONFIG = {
    "version": 1,
    "timezone": "UTC",
    "notifiers": {"log": {"type": "log"}},
    "cameras": {
        "hall": {
            "source": {"url": "rtsp://unused"},
            "detectors": {"motion": {}},
            "plugins": {"first_activity": {"window": "always", "min_motion_s": 1}},
        }
    },
}


def write_clip(path: Path, *, moving_from: float | None, seconds: float = 6.0) -> Path:
    """Still grey frames; from *moving_from* s on, a bright block moves across."""
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), FPS, SHAPE[1::-1])
    for i in range(int(seconds * FPS)):
        image = np.full(SHAPE, 30, np.uint8)
        if moving_from is not None and i / FPS >= moving_from:
            x = (i * 3) % (SHAPE[1] - 16)
            image[10:40, x : x + 16] = 220
        writer.write(image)
    writer.release()
    return path


@pytest.fixture
def clips(tmp_path) -> dict[str, Path]:
    return {
        "moving": write_clip(tmp_path / "moving.avi", moving_from=2.0),
        "still": write_clip(tmp_path / "still.avi", moving_from=None),
    }


@pytest.fixture
def config():
    return parse_config(CONFIG, {})


# ---------------------------------------------------------------- running


def test_replay_runs_the_camera_pipeline_in_media_time(config, clips):
    run = replay_clip(config, "hall", clips["moving"])
    assert run.frames == 12  # 6 s at analysis_fps 2
    (first,) = run.events
    assert first.event.type == "activity.first_of_day"
    assert first.offset_s == pytest.approx(3.0)  # motion from 2.0 s, sustained for 1 s
    assert set(run.timings) == {"motion"}
    assert run.timings["motion"]["ms_mean"] is not None
    assert replay_clip(config, "hall", clips["still"]).events == []


def test_replay_is_deterministic(config, clips):
    first = [
        (e.event.type, e.offset_s) for e in replay_clip(config, "hall", clips["moving"]).events
    ]
    again = [
        (e.event.type, e.offset_s) for e in replay_clip(config, "hall", clips["moving"]).events
    ]
    assert first == again


def test_replay_delivers_only_with_notify(config, clips, caplog):
    with caplog.at_level(logging.INFO, logger="ipcam.alerts"):
        replay_clip(config, "hall", clips["moving"])
        assert "activity.first_of_day" not in caplog.text
        replay_clip(config, "hall", clips["moving"], notify=True)
    assert "activity.first_of_day" in caplog.text


def test_unknown_camera(config, clips):
    with pytest.raises(ConfigError, match="unknown camera 'nope'"):
        replay_clip(config, "nope", clips["moving"])


# ---------------------------------------------------------------- labels and scoring


def replayed(type_: str, offset: float) -> ReplayedEvent:
    start = datetime(2026, 11, 30, tzinfo=UTC)
    event = Event(camera="hall", plugin="p", type=type_, severity=Severity.INFO, title="t",
                  time=start + timedelta(seconds=offset))  # fmt: skip
    return ReplayedEvent(event, offset)


LABELS = Labels(version=1, tolerance_s=2, types=["fall.confirmed"], clips={})


def test_score_hits_misses_false_alarms_and_delay():
    events = [replayed("fall.confirmed", t) for t in (11.0, 30.0, 61.0)]
    labels = [
        Label(type="fall.confirmed", at=10.0),  # hit by 11.0 (delay +1)
        Label(type="fall.confirmed", at=50.0),  # nothing within 2 s: miss
        Label(type="fall.confirmed", at=58.0, tolerance_s=5),  # hit by 61.0 (own window)
    ]
    result = score(events, labels, LABELS)
    assert (result.hits, result.misses, result.false_alarms) == (2, 1, 1)  # 30.0 is false
    assert result.delays == [1.0, 3.0]
    assert result.mean_delay_s == 2.0


def test_score_ignores_unscored_types_and_matches_each_event_once():
    labels_file = Labels(version=1, types=["fall.confirmed"], clips={})
    events = [replayed("fall.suspected", 10.0), replayed("fall.confirmed", 10.5)]
    labels = [Label(type="fall.confirmed", at=10.0), Label(type="fall.confirmed", at=11.0)]
    result = score(events, labels, labels_file)
    assert (result.hits, result.misses, result.false_alarms) == (1, 1, 0)


def test_score_totals_and_table():
    total = Score()
    total.add(Score(hits=1, delays=[2.0]))
    total.add(Score(misses=1, false_alarms=2))
    assert total.to_dict() == {
        "hits": 1, "misses": 1, "false_alarms": 2, "mean_delay_s": 2.0, "delays_s": [2.0],
    }  # fmt: skip
    assert Score().mean_delay_s is None
    table = score_table({"clip.mp4": Score(hits=1, delays=[0.5])}, total)
    lines = table.splitlines()
    assert lines[0].split() == ["clip", "hits", "misses", "false", "alarms", "mean", "delay", "s"]
    assert lines[1].split() == ["clip.mp4", "1", "0", "0", "0.5"]
    assert lines[2].split() == ["TOTAL", "1", "1", "2", "2.0"]


def write_labels(path: Path, data) -> Path:
    path.write_text(yaml.safe_dump(data))
    return path


def test_load_labels(tmp_path):
    good = write_labels(tmp_path / "l.yaml", {
        "version": 1, "clips": {"a.mp4": [{"type": "fall.confirmed", "at": 3}], "b.mp4": []},
    })  # fmt: skip
    labels = load_labels(good)
    assert labels.scored_types == {"fall.confirmed"}
    assert labels.tolerance_s == 5.0
    assert labels.for_clip(Path("/clips/b.mp4")) == []
    with pytest.raises(ConfigError, match=r"no entry for clip 'c\.mp4'"):
        labels.for_clip(Path("c.mp4"))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"version": 2, "clips": {}}, "invalid labels"),
        ({"version": 1, "clips": {"a": [{"type": "x", "at": -1}]}}, "invalid labels"),
        ({"version": 1, "clips": {"a": []}}, "list the scored `types`"),
        ("version: [", "invalid labels"),
    ],
)
def test_invalid_labels(tmp_path, data, message):
    path = tmp_path / "l.yaml"
    path.write_text(data if isinstance(data, str) else yaml.safe_dump(data))
    with pytest.raises(ConfigError, match=message):
        load_labels(path)


def test_unreadable_labels(tmp_path):
    with pytest.raises(ConfigError, match="cannot read labels"):
        load_labels(tmp_path / "missing.yaml")


def test_score_runs(config, clips):
    runs = [replay_clip(config, "hall", clip) for clip in clips.values()]
    labels = Labels(version=1, tolerance_s=1, clips={
        "moving.avi": [{"type": "activity.first_of_day", "at": 3.0}],
        "still.avi": [{"type": "activity.first_of_day", "at": 1.0}],
    })  # fmt: skip
    scores, total = score_runs(runs, labels)
    assert scores["moving.avi"].hits == 1
    assert scores["still.avi"].misses == 1
    assert (total.hits, total.misses, total.false_alarms) == (1, 1, 0)


# ---------------------------------------------------------------- CLI


@pytest.fixture
def config_file(tmp_path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(CONFIG))
    return path


def cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = main(list(args), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_cli_replay_prints_events_scores_and_timings(config_file, clips, tmp_path):
    labels = write_labels(tmp_path / "labels.yaml", {
        "version": 1, "tolerance_s": 1,
        "clips": {"moving.avi": [{"type": "activity.first_of_day", "at": 3}], "still.avi": []},
    })  # fmt: skip
    code, out, _ = cli("-c", str(config_file), "replay", str(clips["moving"]),
                       str(clips["still"]), "--expect", str(labels))  # fmt: skip
    assert code == 0
    event_line, *_ = out.splitlines()
    assert json.loads(event_line)["offset_s"] == 3.0
    assert "TOTAL" in out
    assert "ms p95" in out


def test_cli_replay_json(config_file, clips, tmp_path):
    labels = write_labels(tmp_path / "labels.yaml", {
        "version": 1, "types": ["activity.first_of_day"], "clips": {"moving.avi": []},
    })  # fmt: skip
    code, out, _ = cli("-c", str(config_file), "replay", str(clips["moving"]),
                       "--camera", "hall", "--expect", str(labels), "--json")  # fmt: skip
    assert code == 0
    document = json.loads(out)
    (clip,) = document["clips"]
    assert clip["clip"] == "moving.avi"
    assert clip["score"]["false_alarms"] == 1  # an event where none was expected
    assert document["total"]["false_alarms"] == 1
    assert set(clip["timings"]["motion"]) == {"ms_mean", "ms_p95"}


def test_cli_replay_without_labels_has_no_score(config_file, clips):
    code, out, _ = cli("-c", str(config_file), "replay", str(clips["still"]), "--json")
    assert code == 0
    assert "total" not in json.loads(out)


def test_cli_replay_errors(config_file, clips, tmp_path):
    labels = write_labels(tmp_path / "labels.yaml", {"version": 1, "types": ["x"], "clips": {}})
    code, _, err = cli("-c", str(config_file), "replay", str(clips["moving"]), "--expect",
                       str(labels))  # fmt: skip
    assert code == 2
    assert "no entry for clip 'moving.avi'" in err
    code, _, err = cli("-c", str(config_file), "replay", str(tmp_path / "missing.mp4"))
    assert code == 2
    assert "missing.mp4" in err
    two = tmp_path / "two.yaml"
    data = {**CONFIG, "cameras": {**CONFIG["cameras"], "kitchen": CONFIG["cameras"]["hall"]}}
    two.write_text(yaml.safe_dump(data))
    code, _, err = cli("-c", str(two), "replay", str(clips["moving"]))
    assert code == 2
    assert "--camera" in err


def test_cli_replay_without_labels_prints_events_and_timings_only(config_file, clips):
    code, out, _ = cli("-c", str(config_file), "replay", str(clips["moving"]))
    assert code == 0
    assert "TOTAL" not in out
    assert "ms mean" in out
