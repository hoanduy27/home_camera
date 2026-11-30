"""Standard annotation vocabulary: the facts built-in detectors produce.

Plugins read these from a :class:`~ipcam.frames.Frame`; contributors may
define further keys in their own packages.
"""

from dataclasses import dataclass
from enum import IntEnum

import numpy as np

from ipcam.frames import Key

type Box = tuple[int, int, int, int]
"""``(x1, y1, x2, y2)`` in frame pixels, ``x2``/``y2`` exclusive."""


@dataclass(frozen=True, slots=True)
class Motion:
    """How much of the frame changed against the detector's background."""

    ratio: float
    """Changed fraction of the (downscaled) image, 0..1."""
    moving: bool
    """Whether ``ratio`` reached the detector's ``min_area``."""
    mask_bbox: Box | None = None
    """Bounding box of all changed pixels, or ``None`` when nothing changed."""


MOTION: Key[Motion] = Key("motion", Motion, doc="pixel change against a running background")
"""Provided by the ``motion`` detector."""


class Keypoint(IntEnum):
    """The 17 COCO keypoints, as row indices into :attr:`Person.keypoints`."""

    NOSE = 0
    LEFT_EYE = 1
    RIGHT_EYE = 2
    LEFT_EAR = 3
    RIGHT_EAR = 4
    LEFT_SHOULDER = 5
    RIGHT_SHOULDER = 6
    LEFT_ELBOW = 7
    RIGHT_ELBOW = 8
    LEFT_WRIST = 9
    RIGHT_WRIST = 10
    LEFT_HIP = 11
    RIGHT_HIP = 12
    LEFT_KNEE = 13
    RIGHT_KNEE = 14
    LEFT_ANKLE = 15
    RIGHT_ANKLE = 16


KEYPOINT_COUNT = len(Keypoint)
"""COCO-17."""
XY = 2
"""Columns of :attr:`Person.keypoints`: ``x``, ``y``."""


@dataclass(frozen=True, slots=True, eq=False)
class Person:
    """One detected person, in frame pixel coordinates."""

    box: tuple[float, float, float, float]
    """``(x1, y1, x2, y2)``."""
    score: float
    """Person confidence, 0..1."""
    keypoints: np.ndarray
    """``float32`` array of shape ``(17, 2)``: ``x, y`` per :class:`Keypoint`."""
    keypoint_scores: np.ndarray
    """``float32`` array of shape ``(17,)``: confidence per keypoint, 0..1."""

    def __post_init__(self) -> None:
        """Validate shapes; arrays are made read-only so frames stay immutable."""
        if self.keypoints.shape != (KEYPOINT_COUNT, XY):
            msg = f"keypoints must have shape ({KEYPOINT_COUNT}, {XY})"
            raise ValueError(msg)
        if self.keypoint_scores.shape != (KEYPOINT_COUNT,):
            msg = f"keypoint_scores must have shape ({KEYPOINT_COUNT},)"
            raise ValueError(msg)
        self.keypoints.flags.writeable = False
        self.keypoint_scores.flags.writeable = False

    @property
    def width(self) -> float:
        """Box width in pixels."""
        return self.box[2] - self.box[0]

    @property
    def height(self) -> float:
        """Box height in pixels."""
        return self.box[3] - self.box[1]


@dataclass(frozen=True, slots=True, eq=False)
class Track:
    """One person followed across frames by a tracker."""

    track_id: int
    """Stable while the tracker follows this person; never reused within a run."""
    person: Person
    """The latest detection matched to this track."""
    first_seen: float
    """Monotonic time the track started."""
    last_seen: float
    """Monotonic time of the latest matched detection."""
    matched: bool
    """Whether this frame had a detection for the track (``False``: kept while missing)."""


PEOPLE: Key[tuple] = Key("people", tuple, doc="tuple[Person, ...]: people with COCO-17 keypoints")
"""Provided by pose detectors (``yolo_pose``, ``yolo_pose_ultralytics``, ``rtmo_pose``)."""
TRACKS: Key[tuple] = Key("tracks", tuple, doc="tuple[Track, ...]: people followed across frames")
"""Provided by the ``tracker`` detector."""
