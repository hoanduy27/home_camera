"""Regression: tracker -> FallAnalyzer on what the real pose models output.

Fixtures are YOLO-pose (OpenVINO) and RTMO (ONNX Runtime) detections sampled
at 2 fps. Only boxes and keypoints are stored, never images.

- ``pose-synthetic-*``: a COCO photo of a standing person, upright for 12 s,
  then rotated to lying within 0.5 s and held; the standing clip never falls.
- ``pose-live-*``: staged falls and look-alikes from a raised indoor camera
  looking down at a room (live session 2026-11-30), cropped around the
  labelled events. Ground truth, clip-relative seconds:

  - ``a3``: fall toward the camera at ~35.5, down until ~61; second fall at
    ~74, curled up on the floor ~76-93, up at ~94-96.
  - ``b``: quick fall at ~31.5, up again by ~37-40 (a suspicion, no confirmation).
  - ``aside``: sideways falls at ~36.5 (down until ~67, upper body behind
    a chair) and ~82 (down until ~121).
  - ``f``: walks in at ~21, falls at ~27, down until ~41.
  - ``cde``: sitting down fast, lying down slowly (kneel, then lie), picking
    something up from the floor: no events.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from ipcam import testing
from ipcam.detectors import DetectorContext
from ipcam.detectors.tracker import Tracker
from ipcam.plugins._fall import FallAnalyzer
from ipcam.sdk.annotations import PEOPLE, TRACKS, Person

FIXTURES = Path(__file__).parent / "fixtures"
MODELS = ["yolo_pose", "rtmo_pose"]


def load(name: str, model: str) -> list[tuple[float, tuple[Person, ...]]]:
    document = json.loads((FIXTURES / name).read_text())
    return [
        (
            step["t"],
            tuple(
                Person(
                    box=tuple(p["box"]),
                    score=p["score"],
                    keypoints=np.asarray(p["keypoints"], np.float32),
                    keypoint_scores=np.asarray(p["keypoint_scores"], np.float32),
                )
                for p in step["people"]
            ),
        )
        for step in document["models"][model]
    ]


def frame_size(name: str) -> tuple[int, int]:
    height, width = json.loads((FIXTURES / name).read_text())["frame_shape"][:2]
    return width, height


def run(series, size: tuple[int, int] | None = None) -> list[tuple[str, int, float]]:
    tracker = Tracker(DetectorContext("c", "C", "tracker"))
    analyzer = FallAnalyzer()
    events = []
    for t, people in series:
        tracks = tracker.detect(testing.make_frame(t, annotations={PEOPLE: people}))[TRACKS]
        events += analyzer.update(t, tracks, size)
    return [(e.kind.value, e.track_id, e.time) for e in events]


def live(clip: str, model: str) -> list[tuple[str, float]]:
    name = f"pose-live-{clip}.json"
    return [(kind, time) for kind, _, time in run(load(name, model), frame_size(name))]


def kinds(events) -> list[str]:
    return [kind for kind, *_ in events]


@pytest.mark.parametrize("model", MODELS)
def test_a_real_fall_keeps_its_track_and_is_confirmed(model):
    events = run(load("pose-synthetic-fall.json", model))
    kinds = [kind for kind, *_ in events]
    assert kinds == ["suspected", "confirmed"]
    (_, suspected_id, suspected_at), (_, confirmed_id, confirmed_at) = events
    assert suspected_id == confirmed_id == 1  # the same person, not a new track
    assert 12.0 <= suspected_at <= 13.5
    assert confirmed_at == pytest.approx(suspected_at + 10)


@pytest.mark.parametrize("model", MODELS)
def test_standing_still_is_never_a_fall(model):
    assert run(load("pose-synthetic-standing.json", model)) == []


# ---------------------------------------------------------------- live session


@pytest.mark.parametrize("model", MODELS)
def test_live_falls_toward_the_camera_and_curled_up(model):
    # 1: the torso stays near vertical in 2D; the box collapses to wide and low.
    # 2: down to the floor within a second, then curled up on the side
    #    (torso ~30 deg, compact box at ~0.4 H) for ~17 s: down, never lying.
    events = live("a3", model)
    assert kinds(events) == ["suspected", "confirmed", "recovered"] * 2
    first, second = events[:3], events[3:]
    assert 35.5 <= first[0][1] <= 38.0
    assert first[1][1] == first[0][1] + 10
    assert first[2][1] >= 61.0
    assert 73.5 <= second[0][1] <= 75.0
    assert second[1][1] == second[0][1] + 10
    assert second[2][1] >= 94.0  # not while still curled up


@pytest.mark.parametrize("model", MODELS)
def test_live_quick_fall_is_suspected_but_not_confirmed(model):
    # Two frames lost to motion blur mid-fall; a one-frame duplicate box must
    # not steal the track (tentative tracks); up again within ~5 s.
    events = live("b", model)
    assert kinds(events) == ["suspected"]
    assert 31.5 <= events[0][1] <= 34.0


@pytest.mark.parametrize("model", MODELS)
def test_live_walk_in_and_fall(model):
    events = live("f", model)
    assert kinds(events) == ["suspected", "confirmed", "recovered"]
    assert 27.0 <= events[0][1] <= 29.0
    assert events[2][1] >= 41.0


def test_live_two_sideways_falls_rtmo():
    # Hips seen from above travel only ~0.2-0.3 H; the first fall is half
    # hidden by a chair.
    events = live("aside", "rtmo_pose")
    assert kinds(events) == ["suspected", "confirmed", "recovered"] * 2
    assert 36.5 <= events[0][1] <= 39.0
    assert 82.0 <= events[3][1] <= 84.0


def test_live_sideways_fall_yolo_lost_while_down():
    # YOLO loses the person for ~28 s while they lie behind the chair: the
    # fall still confirms. It never sees them up again under the same track,
    # so it misses the second fall: the detector's limit, not the analyser's.
    events = live("aside", "yolo_pose")
    assert kinds(events) == ["suspected", "confirmed"]
    assert 36.5 <= events[0][1] <= 39.0


@pytest.mark.parametrize("model", MODELS)
def test_live_look_alikes_are_quiet(model):
    # Sitting down fast, lying down slowly (kneel, then lie), picking up from the floor.
    assert live("cde", model) == []
