"""Regression: tracker -> FallAnalyzer on what the real pose models output.

Fixtures are YOLO-pose (OpenVINO) and RTMO (ONNX Runtime) detections of a
synthetic clip, sampled at 2 fps: a COCO photo of a standing person, upright
for 12 s, then rotated to lying within 0.5 s and held. The standing clip
never falls. (Only boxes and keypoints are stored, no images.)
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


def run(series) -> list[tuple[str, int, float]]:
    tracker = Tracker(DetectorContext("c", "C", "tracker"))
    analyzer = FallAnalyzer()
    events = []
    for t, people in series:
        tracks = tracker.detect(testing.make_frame(t, annotations={PEOPLE: people}))[TRACKS]
        events += analyzer.update(t, tracks)
    return [(e.kind.value, e.track_id, e.time) for e in events]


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
