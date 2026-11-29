import math

import numpy as np
import pytest

from ipcam import testing
from ipcam.detectors import DetectorContext, detectors
from ipcam.detectors.tracker import Tracker, iou, keypoint_distance
from ipcam.sdk.annotations import PEOPLE, TRACKS, Person
from ipcam.testing import make_person

CONTEXT = DetectorContext("cam", "Cam", "tracker")


def step(tracker: Tracker, t: float, *people: Person):
    frame = testing.make_frame(t, annotations={PEOPLE: tuple(people)})
    return tracker.detect(frame)[TRACKS]


def ids(tracks) -> list[tuple[int, bool]]:
    return [(t.track_id, t.matched) for t in tracks]


def test_people_keep_their_ids_while_moving():
    tracker = Tracker(CONTEXT)
    alice, bob = (10.0, 10.0, 60.0, 160.0), (200.0, 10.0, 250.0, 160.0)
    first = step(tracker, 0, make_person(alice), make_person(bob))
    assert ids(first) == [(1, True), (2, True)]
    moved = step(tracker, 0.5, make_person((215.0, 12, 265, 162)), make_person((15.0, 10, 65, 160)))
    by_id = {t.track_id: t.person.box[0] for t in moved}
    assert by_id == {1: 15.0, 2: 215.0}  # matched by overlap, not by order
    assert moved[0].first_seen == 0
    assert moved[0].last_seen == 0.5


def test_missed_detections_keep_the_track_then_expire():
    tracker = Tracker(CONTEXT, max_missed_s=2)
    box = (10.0, 10.0, 60.0, 160.0)
    step(tracker, 0, make_person(box))
    assert ids(step(tracker, 1)) == [(1, False)]  # missing, kept with its last detection
    assert ids(step(tracker, 2)) == [(1, False)]
    assert ids(step(tracker, 2.5)) == []  # gone after max_missed_s
    assert ids(step(tracker, 3, make_person(box))) == [(2, True)]  # ids are never reused


def test_track_returns_after_a_short_miss():
    tracker = Tracker(CONTEXT, max_missed_s=5)
    box = (10.0, 10.0, 60.0, 160.0)
    step(tracker, 0, make_person(box))
    step(tracker, 1)
    back = step(tracker, 3, make_person(box))
    assert ids(back) == [(1, True)]
    assert back[0].first_seen == 0


def test_low_overlap_starts_a_new_track():
    tracker = Tracker(CONTEXT, min_iou=0.5, max_missed_s=0)
    step(tracker, 0, make_person((0.0, 0, 50, 100)))
    assert ids(step(tracker, 1, make_person((40.0, 0, 90, 100)))) == [(2, True)]


def test_keypoints_break_iou_ties():
    tracker = Tracker(CONTEXT)
    step(tracker, 0, make_person((100.0, 0, 150, 150)))
    # Two candidates overlap the track about equally; the standing one's
    # keypoints are where the track's were, the lying one's are not.
    standing = make_person((103.0, 0, 153, 150))
    lying = make_person((97.0, 0, 147, 150), pose="lying")
    tracks = step(tracker, 0.5, lying, standing)
    continued = next(t for t in tracks if t.track_id == 1)
    assert continued.person is standing


def test_reset_drops_tracks_and_restarts_ids():
    tracker = Tracker(CONTEXT)
    step(tracker, 0, make_person((0.0, 0, 50, 100)))
    tracker.reset()
    assert tracker.status() == {"tracks": 0}
    assert ids(step(tracker, 1, make_person((300.0, 0, 350, 100)))) == [(1, True)]


def test_iou_and_keypoint_distance_edge_cases():
    assert iou((0, 0, 0, 0), (0, 0, 0, 0)) == 0.0
    assert iou((0, 0, 10, 10), (5, 0, 15, 10)) == pytest.approx(1 / 3)
    blind = make_person((0.0, 0, 10, 10), keypoint_score=0.0)
    assert keypoint_distance(blind, blind, 0.3) == math.inf
    flat = Person(box=(0, 0, 0, 0), score=1, keypoints=np.zeros((17, 2), np.float32),
                  keypoint_scores=np.ones(17, np.float32))  # fmt: skip
    assert keypoint_distance(flat, flat, 0.3) == math.inf  # zero-size box


def test_registered():
    assert detectors.get("tracker") is Tracker


class TestTrackerContract(testing.DetectorContract):
    component = Tracker
    name = "tracker"
    invalid_options = ({"max_missed_s": -1}, {"min_iou": 0}, {"keypoint_min_score": 2})
