"""``tracker``: follow each person across frames with a stable ``track_id``.

Two greedy stages, as in ByteTrack:

1. **Box IoU.** When two candidate matches overlap about equally, the one
   whose keypoints moved less wins.
2. **Body distance**, for what stage 1 left unmatched. The body point (hip
   midpoint, else box centre) may move at most ``max_body_distance`` body
   lengths (the longer side of the track's box). This is shape-invariant: a
   fall turns a tall box into a wide one (IoU ~0.1) while the hips move
   less than one body length, so the fallen person keeps their track.

A new track is *tentative* until it is matched in a second frame; a
tentative track that misses its next frame is dropped at once (ByteTrack's
unconfirmed tracks). Otherwise a one-frame duplicate detection would live on
for ``max_missed_s`` and could steal the real person's next detection.

Pure NumPy, no model.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from ipcam.sdk import Annotations, Detector, DetectorContext, Frame, detectors
from ipcam.sdk.annotations import PEOPLE, TRACKS, Keypoint, Person, Track

IOU_TIE_STEP = 0.05
"""IoUs within the same step of this size count as a tie, decided by keypoint distance."""
HIPS = (Keypoint.LEFT_HIP, Keypoint.RIGHT_HIP)
HALF = 0.5
CONFIRM_HITS = 2
"""Frames a track must be matched in before it survives a miss."""


@dataclass(slots=True)
class _State:
    person: Person
    first_seen: float
    last_seen: float
    hits: int = 1


def iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    """Intersection over union of two ``x1, y1, x2, y2`` boxes."""
    inter_w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    inter_h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = inter_w * inter_h
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def keypoint_distance(a: Person, b: Person, min_score: float) -> float:
    """Mean distance of keypoints confident in both, relative to *a*'s box diagonal.

    ``inf`` when no keypoint is confident in both (no evidence either way).
    """
    both = (a.keypoint_scores >= min_score) & (b.keypoint_scores >= min_score)
    diagonal = math.hypot(a.width, a.height)
    if not both.any() or diagonal <= 0:
        return math.inf
    distances = np.linalg.norm(a.keypoints[both] - b.keypoints[both], axis=1)
    return float(distances.mean()) / diagonal


def body_point(person: Person, min_score: float) -> np.ndarray:
    """Hip midpoint from the confident hips, else the box centre."""
    confident = [i for i in HIPS if person.keypoint_scores[i] >= min_score]
    if confident:
        return person.keypoints[confident].mean(axis=0)
    x1, y1, x2, y2 = person.box
    return np.array([(x1 + x2) * HALF, (y1 + y2) * HALF], np.float32)


def body_length(person: Person) -> float:
    """The longer side of the box: the same whether upright or lying."""
    return max(person.width, person.height)


@detectors.register("tracker")
class Tracker(Detector):
    """Provides ``TRACKS`` from ``PEOPLE``.

    A confirmed track (matched in two frames or more) survives
    *max_missed_s* without a match (reported with
    ``matched=False`` and its last detection), because a fallen person is
    often partly hidden or poorly detected. Track ids are never reused
    within a run; :meth:`reset` (after a reconnect) drops every track.
    """

    provides = (TRACKS,)
    requires = (PEOPLE,)

    def __init__(
        self,
        context: DetectorContext,
        *,
        max_missed_s: float = 5.0,
        min_iou: float = 0.3,
        max_body_distance: float = 1.0,
        keypoint_min_score: float = 0.3,
    ) -> None:
        """Configure the association.

        Args:
            context: Camera and instance names.
            max_missed_s: How long a track lives on without a matching detection.
            min_iou: Least box overlap for a detection to continue a track (stage 1).
            max_body_distance: Furthest a track's body point may move, in body
                lengths, to continue it without overlap (stage 2; 0 disables it).
            keypoint_min_score: Keypoints below this confidence are ignored for tie-breaks.

        Raises:
            ValueError: If an option is out of range (the message names it).
        """
        super().__init__(context)
        if max_missed_s < 0:
            msg = "max_missed_s must be >= 0"
            raise ValueError(msg)
        if not 0 < min_iou <= 1:
            msg = "min_iou must be within (0, 1]"
            raise ValueError(msg)
        if max_body_distance < 0:
            msg = "max_body_distance must be >= 0"
            raise ValueError(msg)
        if not 0 <= keypoint_min_score <= 1:
            msg = "keypoint_min_score must be within [0, 1]"
            raise ValueError(msg)
        self.max_missed_s = max_missed_s
        self.min_iou = min_iou
        self.max_body_distance = max_body_distance
        self.keypoint_min_score = keypoint_min_score
        self._tracks: dict[int, _State] = {}
        self._next_id = 1

    def detect(self, frame: Frame) -> Annotations:
        """See :meth:`ipcam.sdk.Detector.detect`."""
        now = frame.monotonic
        people: tuple[Person, ...] = frame[PEOPLE]
        matches = self._associate(people)
        matched_tracks = set(matches.values())
        for index, person in enumerate(people):
            track_id = matches.get(index)
            if track_id is None:
                track_id = self._next_id
                self._next_id += 1
                self._tracks[track_id] = _State(person, now, now)
            else:
                state = self._tracks[track_id]
                state.person, state.last_seen = person, now
                state.hits += 1
            matched_tracks.add(track_id)
        for track_id in [t for t in self._tracks if t not in matched_tracks]:
            state = self._tracks[track_id]
            if state.hits < CONFIRM_HITS or now - state.last_seen > self.max_missed_s:
                del self._tracks[track_id]
        tracks = tuple(
            Track(
                track_id=track_id,
                person=state.person,
                first_seen=state.first_seen,
                last_seen=state.last_seen,
                matched=track_id in matched_tracks,
            )
            for track_id, state in sorted(self._tracks.items())
        )
        return {TRACKS: tracks}

    def _associate(self, people: tuple[Person, ...]) -> dict[int, int]:
        """Greedy matching: detection index -> track id."""
        pairs = []
        for track_id, state in self._tracks.items():
            for index, person in enumerate(people):
                overlap = iou(state.person.box, person.box)
                if overlap >= self.min_iou:
                    tie_bucket = math.floor(overlap / IOU_TIE_STEP)
                    distance = keypoint_distance(state.person, person, self.keypoint_min_score)
                    pairs.append((-tie_bucket, distance, -overlap, track_id, index))
        pairs.sort()
        matches: dict[int, int] = {}
        used: set[int] = set()
        for *_, track_id, index in pairs:
            if index not in matches and track_id not in used:
                matches[index] = track_id
                used.add(track_id)
        self._associate_by_distance(people, matches, used)
        return matches

    def _associate_by_distance(
        self, people: tuple[Person, ...], matches: dict[int, int], used: set[int]
    ) -> None:
        """Stage 2: pair leftovers whose body point moved least, within the gate."""
        pairs = []
        for track_id, state in self._tracks.items():
            if track_id in used:
                continue
            origin = body_point(state.person, self.keypoint_min_score)
            reach = self.max_body_distance * body_length(state.person)
            for index, person in enumerate(people):
                if index in matches:
                    continue
                moved = float(np.linalg.norm(body_point(person, self.keypoint_min_score) - origin))
                if moved <= reach:
                    pairs.append((moved, track_id, index))
        pairs.sort()
        for _, track_id, index in pairs:
            if index not in matches and track_id not in used:
                matches[index] = track_id
                used.add(track_id)

    def reset(self) -> None:
        """Drop every track; ids start again from 1."""
        self._tracks.clear()
        self._next_id = 1

    def status(self) -> Mapping[str, object]:
        """Live tracks, for ``/cameras``."""
        return {"tracks": len(self._tracks)}
