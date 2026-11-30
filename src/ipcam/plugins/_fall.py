"""Fall heuristic: a pure, per-track state machine fed ``(time, tracks)``.

No model or video needed; see docs/architecture/plugins/fall-detection.md.

The state machine (:class:`FallAnalyzer`) asks a swappable
:class:`FallScorer` three questions about a track's recent observations:
is the person *collapsing* (a sudden loss of height from standing), *down*
(lying, curled up or slumped at floor level), *upright*?
:class:`HeuristicScorer` answers them from boxes and keypoints; a learned
skeleton-sequence classifier can replace it behind the same interface.

- **Suspected**: a collapse that *ends down*: the observation that shows
  the person down also shows the sudden loss of height from standing tall
  (standing to the floor within the scorer's drop window). Kneeling or
  sitting down first and lying down afterwards is two slower steps, not a
  fall. Or: a collapse after which the person vanishes for ``vanish_s``, in
  place (not at the frame edge, and nobody tracked before is on the spot).
- **Confirmed**: not recovered ``confirm_s`` after the suspicion. Missing
  detections never reset this timer: a fallen person is often occluded or
  poorly detected, and a track that vanishes keeps its state. Someone who
  is upright again but not yet for ``recover_s`` is given that long first.
- **Recovered**: upright again, ``recover_s`` after first getting up, with
  no down posture in between (a frame of leaning while getting up doesn't
  restart the clock; going down again does). After a suspicion this
  returns quietly to upright; after a confirmed fall it is reported.

Every cue is measured in units of the person's own standing height, so it
holds whatever the camera's angle or distance. Thresholds are starting
points set from measurements across the whole clip set, never fitted to one
clip (D-014).
"""

import math
import weakref
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

import numpy as np

from ipcam.sdk.annotations import Keypoint, Person, Track

HIPS = (Keypoint.LEFT_HIP, Keypoint.RIGHT_HIP)
SHOULDERS = (Keypoint.LEFT_SHOULDER, Keypoint.RIGHT_SHOULDER)
HEAD = (
    Keypoint.NOSE,
    Keypoint.LEFT_EYE,
    Keypoint.RIGHT_EYE,
    Keypoint.LEFT_EAR,
    Keypoint.RIGHT_EAR,
)
RIGHT_ANGLE_DEG = 90.0
"""Upper bound of a torso angle from vertical."""
LYING_CUE_COUNT = 4
"""Lying cues the heuristic scorer knows: torso angle, wide box, head low, box low."""
EDGE_FRACTION = 0.02
"""A box within this fraction of the frame size from a border is leaving the view."""
HALF = 0.5

Box = tuple[float, float, float, float]


class Phase(StrEnum):
    """Where a track is in the state machine."""

    UPRIGHT = "upright"
    SUSPECTED = "suspected"
    CONFIRMED = "confirmed"


class FallKind(StrEnum):
    """What a :class:`FallEvent` reports."""

    SUSPECTED = "suspected"
    CONFIRMED = "confirmed"
    RECOVERED = "recovered"


@dataclass(frozen=True, slots=True)
class FallEvent:
    """A state change of one track."""

    kind: FallKind
    track_id: int
    time: float
    """Monotonic time of the change."""
    down_s: float = 0.0
    """Seconds since the suspicion (0 for ``suspected``)."""


# --------------------------------------------------------------------------- scorer interface
@dataclass(frozen=True, slots=True, eq=False, weakref_slot=True)
class Observation:
    """One detection of a track (compared by identity, so scorers can cache per observation)."""

    time: float
    person: Person
    at_edge: bool = False
    """The box touches the frame border: part of the body may be cut off."""


@dataclass(frozen=True, slots=True)
class Evidence:
    """What a scorer concludes from a track's history, as of its latest observation."""

    collapsing: bool
    """A sudden loss of height from standing just happened."""
    down: bool
    """Lying, or at floor level (curled up, slumped, sitting on the floor)."""
    upright: bool
    """Standing (or sitting) up, clear of the floor."""
    collapse: float | None = None
    """The score behind ``collapsing``, for diagnostics."""


class FallScorer(Protocol):
    """Turns a track's recent observations into :class:`Evidence`.

    The analyser keeps each track's observations of the last ``history_s``
    seconds and calls :meth:`evidence` after every new one.
    """

    history_s: float
    """How much of a track's past the scorer looks at."""

    def evidence(self, history: Sequence[Observation]) -> Evidence:
        """Judge *history* (oldest first; the last item is the newest observation)."""
        ...  # pragma: no cover - protocol


# --------------------------------------------------------------------------- heuristic scorer
@dataclass(frozen=True, slots=True)
class Posture:
    """What one detection says about a person's pose."""

    top: float
    """Top edge of the box (the head, or what is visible of it), pixels."""
    height: float
    """Box height, pixels."""
    hip_y: float | None
    """Mean confident hip height in pixels (``y`` grows downwards), if visible."""
    head_y: float | None
    """Mean confident head-keypoint height in pixels, if visible."""
    torso_angle: float | None
    """Torso angle from vertical, degrees (0 upright, 90 horizontal), if visible."""
    wide: bool
    """Box wider than tall (by the scorer's ``lying_aspect``)."""


def _mean_point(person: Person, indices: Sequence[int], min_score: float) -> np.ndarray | None:
    confident = [i for i in indices if person.keypoint_scores[i] >= min_score]
    if not confident:
        return None
    return person.keypoints[confident].mean(axis=0)


class HeuristicScorer:
    """Perspective-robust cues from boxes and keypoints.

    The person's **scale** ``H`` is their tallest standing box (upright
    torso, box taller than wide, clear of the floor) within
    ``height_window_s`` of the last time they were seen standing. It is
    remembered for ``scale_memory_s`` while they don't stand (sitting, or
    down on the floor), so a fallen person never becomes their own yardstick.
    Every cue is a fraction of ``H``.

    - **Floor level**: a box at most ``lying_height`` x ``H`` tall.
    - A box at the frame edge may be cut off, so it is never taken as floor
      level or as the end of a collapse (someone walking out of view).
    - **Collapse**: the mean of the available drops within
      ``drop_window_s`` (box height shrinking, top edge dropping, hips
      dropping), counted only if the person stood tall (within
      ``drop_fraction`` of ``H``) inside that window. Seen from above, a
      falling person's hips barely move while the box collapses; seen from
      the side, all three move. No single cue decides.
    - **Down**: at floor level, or at least ``min_lying_cues`` lying cues
      (torso at least ``lying_angle_deg`` from vertical; box wider than
      tall; head at or below hip level; floor level). A curled-up or slumped
      person is down without looking horizontal; a fall toward the camera
      keeps the 2D torso near vertical.
    - **Upright**: torso within ``upright_angle_deg`` of vertical, in a box
      taller than wide, clear of the floor.
    """

    def __init__(  # noqa: PLR0913 - every threshold is a documented option
        self,
        *,
        drop_fraction: float = 0.3,
        drop_window_s: float = 2.0,
        lying_angle_deg: float = 60.0,
        upright_angle_deg: float = 30.0,
        lying_aspect: float = 1.0,
        lying_height: float = 0.5,
        min_lying_cues: int = 2,
        height_window_s: float = 10.0,
        scale_memory_s: float = 120.0,
        keypoint_min_score: float = 0.3,
    ) -> None:
        """Configure the cues.

        Args:
            drop_fraction: Collapse score (mean drop, as a fraction of ``H``) that
                counts; standing within this fraction of ``H`` is standing tall.
            drop_window_s: A collapse must happen within this time (falls are fast).
            lying_angle_deg: A torso at least this far from vertical is a lying cue.
            upright_angle_deg: A torso at most this far from vertical can be upright.
            lying_aspect: A box wider than ``lying_aspect`` x its height is a lying cue.
            lying_height: A box at most this fraction of ``H`` tall is at floor level.
            min_lying_cues: Lying cues that make a posture down even above floor level.
            height_window_s: ``H`` is the tallest standing box within this time
                of the last standing observation.
            scale_memory_s: How long ``H`` is remembered without standing.
            keypoint_min_score: Keypoints below this confidence are ignored.

        Raises:
            ValueError: If an option is out of range (the message names it).
        """
        positive = {
            "drop_fraction": drop_fraction,
            "drop_window_s": drop_window_s,
            "lying_aspect": lying_aspect,
            "lying_height": lying_height,
            "height_window_s": height_window_s,
        }
        for name, value in positive.items():
            if value <= 0:
                msg = f"{name} must be > 0"
                raise ValueError(msg)
        if drop_fraction >= 1:
            msg = "drop_fraction must be < 1"
            raise ValueError(msg)
        if scale_memory_s < max(height_window_s, drop_window_s):
            msg = "scale_memory_s must be >= height_window_s and drop_window_s"
            raise ValueError(msg)
        if not 0 <= upright_angle_deg < lying_angle_deg <= RIGHT_ANGLE_DEG:
            msg = "need 0 <= upright_angle_deg < lying_angle_deg <= 90"
            raise ValueError(msg)
        if not 1 <= min_lying_cues <= LYING_CUE_COUNT:
            msg = f"min_lying_cues must be within [1, {LYING_CUE_COUNT}]"
            raise ValueError(msg)
        if not 0 <= keypoint_min_score <= 1:
            msg = "keypoint_min_score must be within [0, 1]"
            raise ValueError(msg)
        self.drop_fraction = drop_fraction
        self.drop_window_s = drop_window_s
        self.lying_angle_deg = lying_angle_deg
        self.upright_angle_deg = upright_angle_deg
        self.lying_aspect = lying_aspect
        self.lying_height = lying_height
        self.min_lying_cues = min_lying_cues
        self.height_window_s = height_window_s
        self.keypoint_min_score = keypoint_min_score
        self.history_s = scale_memory_s
        self._postures: weakref.WeakKeyDictionary[Observation, Posture] = (
            weakref.WeakKeyDictionary()
        )

    def posture(self, person: Person) -> Posture:
        """Box, hip, head and torso geometry of one detection."""
        hips = _mean_point(person, HIPS, self.keypoint_min_score)
        shoulders = _mean_point(person, SHOULDERS, self.keypoint_min_score)
        head = _mean_point(person, HEAD, self.keypoint_min_score)
        angle = None
        if hips is not None and shoulders is not None:
            dx, dy = shoulders - hips
            if dx or dy:
                angle = math.degrees(math.atan2(abs(float(dx)), abs(float(dy))))
        return Posture(
            top=float(person.box[1]),
            height=person.height,
            hip_y=None if hips is None else float(hips[1]),
            head_y=None if head is None else float(head[1]),
            torso_angle=angle,
            wide=person.width > person.height * self.lying_aspect,
        )

    def _posture_of(self, observation: Observation) -> Posture:
        posture = self._postures.get(observation)
        if posture is None:
            posture = self._postures[observation] = self.posture(observation.person)
        return posture

    def is_upright(self, posture: Posture) -> bool:
        """Torso near vertical in a box taller than wide (floor level not considered)."""
        return (
            posture.torso_angle is not None
            and posture.torso_angle <= self.upright_angle_deg
            and not posture.wide
        )

    def at_floor_level(self, posture: Posture, scale: float | None) -> bool:
        """A box at most ``lying_height`` x ``H`` tall (unknown ``H``: no)."""
        return scale is not None and posture.height <= self.lying_height * scale

    def lying_cues(self, posture: Posture, scale: float | None) -> int:
        """How many lying cues *posture* shows (*scale* is ``H``, if known)."""
        cues = (
            posture.torso_angle is not None and posture.torso_angle >= self.lying_angle_deg,
            posture.wide,
            posture.head_y is not None
            and posture.hip_y is not None
            and posture.head_y >= posture.hip_y,
            self.at_floor_level(posture, scale),
        )
        return sum(cues)

    def standing(self, postures: Sequence[tuple[float, Posture]]) -> list[tuple[float, float]]:
        """``(time, height)`` of the standing observations, oldest first.

        Standing: upright, and not at floor level against ``H`` as it was then.
        """
        standing: list[tuple[float, float]] = []
        for time, posture in postures:
            if not self.is_upright(posture):
                continue
            if not self.at_floor_level(posture, self._scale(standing)):
                standing.append((time, posture.height))
        return standing

    def _scale(self, standing: Sequence[tuple[float, float]]) -> float | None:
        if not standing:
            return None
        since = standing[-1][0] - self.height_window_s
        tallest = 0.0
        for time, height in reversed(standing):
            if time < since:
                break
            tallest = max(tallest, height)
        return tallest

    def collapse(
        self, postures: Sequence[tuple[float, Posture]], now: float, scale: float
    ) -> float:
        """Mean drop (fraction of ``H``) of box height, top edge and hips within the window."""
        since = now - self.drop_window_s
        window = [p for t, p in postures if t >= since]
        current = window[-1]
        drops = [
            max(p.height for p in window) - current.height,
            current.top - min(p.top for p in window),
        ]
        if current.hip_y is not None:
            drops.append(current.hip_y - min(p.hip_y for p in window if p.hip_y is not None))
        return float(np.mean(drops)) / scale

    def evidence(self, history: Sequence[Observation]) -> Evidence:
        """See :meth:`FallScorer.evidence`."""
        postures = [(o.time, self._posture_of(o)) for o in history]
        now, current = postures[-1]
        standing = self.standing(postures)
        scale = self._scale(standing)
        clipped = history[-1].at_edge  # a cut-off box doesn't measure the body's height
        floor = not clipped and self.at_floor_level(current, scale)
        collapse = None
        collapsing = False
        if scale is not None:
            collapse = self.collapse(postures, now, scale)
            tall = (1 - self.drop_fraction) * scale
            stood_tall = any(t >= now - self.drop_window_s and h >= tall for t, h in standing)
            collapsing = not clipped and stood_tall and collapse >= self.drop_fraction
        return Evidence(
            collapsing=collapsing,
            down=floor or self.lying_cues(current, scale) >= self.min_lying_cues,
            upright=self.is_upright(current) and not floor,
            collapse=collapse,
        )


# --------------------------------------------------------------------------- state machine
@dataclass(slots=True)
class _TrackState:
    first_seen: float
    last_seen: float
    last_box: Box
    phase: Phase = Phase.UPRIGHT
    since: float = 0.0
    """When the current suspicion started."""
    upright_since: float | None = None
    evidence: Evidence | None = None
    """Of the latest observation."""
    absence_checked: bool = False
    """Whether the vanish-after-collapse rule has judged the current absence."""
    history: deque[Observation] = field(default_factory=deque)


def _centre(box: Box) -> tuple[float, float]:
    x1, y1, x2, y2 = box
    return (x1 + x2) * HALF, (y1 + y2) * HALF


def _at_edge(box: Box, frame_size: tuple[int, int]) -> bool:
    width, height = frame_size
    x1, y1, x2, y2 = box
    margin_x, margin_y = EDGE_FRACTION * width, EDGE_FRACTION * height
    return x1 <= margin_x or y1 <= margin_y or x2 >= width - margin_x or y2 >= height - margin_y


class FallAnalyzer:
    """One fall state machine per track id. Pure: time comes from the caller."""

    def __init__(
        self,
        scorer: FallScorer | None = None,
        *,
        vanish_s: float = 3.0,
        confirm_s: float = 10.0,
        recover_s: float = 3.0,
        forget_s: float = 600.0,
    ) -> None:
        """Configure the state machine (see the module docstring).

        Args:
            scorer: Judges each track's observations; a default
                :class:`HeuristicScorer` if omitted.
            vanish_s: Unseen this long right after a collapse is suspicious.
            confirm_s: Down this long after a suspicion confirms the fall.
            recover_s: Upright this long ends a suspicion or a confirmed fall.
            forget_s: State of a track unseen this long is dropped.

        Raises:
            ValueError: If an option is out of range (the message names it).
        """
        positive = {
            "vanish_s": vanish_s,
            "confirm_s": confirm_s,
            "forget_s": forget_s,
        }
        for name, value in positive.items():
            if value <= 0:
                msg = f"{name} must be > 0"
                raise ValueError(msg)
        if recover_s < 0:
            msg = "recover_s must be >= 0"
            raise ValueError(msg)
        self.scorer: FallScorer = scorer if scorer is not None else HeuristicScorer()
        self.vanish_s = vanish_s
        self.confirm_s = confirm_s
        self.recover_s = recover_s
        self.forget_s = forget_s
        self._tracks: dict[int, _TrackState] = {}

    # ------------------------------------------------------------------ updates
    def update(
        self,
        now: float,
        tracks: Sequence[Track],
        frame_size: tuple[int, int] | None = None,
    ) -> list[FallEvent]:
        """Feed one analysed frame's tracks at monotonic time *now*; return state changes.

        Args:
            now: Monotonic time of the frame.
            tracks: The frame's tracks; only matched ones are observations.
            frame_size: ``(width, height)`` of the frame. Boxes at its border
                may be cut off, and a person who vanished there left the view.

        Returns:
            The state changes, oldest first.
        """
        events: list[FallEvent] = []
        matched = [t for t in tracks if t.matched]
        for track in matched:
            state = self._tracks.setdefault(
                track.track_id,
                _TrackState(first_seen=now, last_seen=now, last_box=track.person.box),
            )
            observation = Observation(
                now,
                track.person,
                at_edge=frame_size is not None and _at_edge(track.person.box, frame_size),
            )
            events += self._observe(track.track_id, state, observation)
        for track_id, state in list(self._tracks.items()):
            events += self._vanished(track_id, state, now, matched, frame_size)
            events += self._advance(track_id, state, now)
            if now - state.last_seen > self.forget_s:
                del self._tracks[track_id]
        return events

    def _observe(
        self, track_id: int, state: _TrackState, observation: Observation
    ) -> list[FallEvent]:
        now = observation.time
        state.last_seen, state.last_box = now, observation.person.box
        state.absence_checked = False
        state.history.append(observation)
        while state.history[0].time < now - self.scorer.history_s:
            state.history.popleft()
        evidence = state.evidence = self.scorer.evidence(state.history)
        if evidence.down:
            state.upright_since = None
        elif evidence.upright and state.upright_since is None:
            state.upright_since = now
        if state.phase is Phase.UPRIGHT and evidence.collapsing and evidence.down:
            state.phase, state.since = Phase.SUSPECTED, now
            return [FallEvent(FallKind.SUSPECTED, track_id, now)]
        return []

    def _vanished(
        self,
        track_id: int,
        state: _TrackState,
        now: float,
        matched: Sequence[Track],
        frame_size: tuple[int, int] | None,
    ) -> list[FallEvent]:
        """Collapsing, then gone for ``vanish_s``: suspicious if gone in place."""
        if (
            state.phase is not Phase.UPRIGHT
            or state.absence_checked
            or now - state.last_seen < self.vanish_s
        ):
            return []
        state.absence_checked = True
        if state.evidence is None or not state.evidence.collapsing:
            return []
        if frame_size is not None and _at_edge(state.last_box, frame_size):
            return []  # left the view: no evidence either way
        if self._spot_taken(track_id, state, matched):
            return []  # someone tracked before is there: a duplicate box or a bystander
        state.phase, state.since = Phase.SUSPECTED, state.last_seen
        state.upright_since = None  # last seen collapsing: not upright
        return [FallEvent(FallKind.SUSPECTED, track_id, now)]

    def _spot_taken(self, track_id: int, state: _TrackState, matched: Sequence[Track]) -> bool:
        """Whether a track already known when *track_id* vanished is now on its last spot.

        A track first seen afterwards may be the fallen person re-detected,
        so it doesn't count.
        """
        cx, cy = _centre(state.last_box)
        x1, y1, x2, y2 = state.last_box
        reach = max(x2 - x1, y2 - y1)
        for track in matched:
            other = self._tracks[track.track_id]
            if track.track_id == track_id or other.first_seen > state.last_seen:
                continue
            ox, oy = _centre(track.person.box)
            if math.hypot(ox - cx, oy - cy) <= reach:
                return True
        return False

    def _advance(self, track_id: int, state: _TrackState, now: float) -> list[FallEvent]:
        """Time-driven transitions; they happen with or without a detection."""
        recovered = (
            state.upright_since is not None
            and state.evidence is not None
            and state.evidence.upright
            and now - state.upright_since >= self.recover_s
        )
        down_s = now - state.since
        if state.phase is Phase.SUSPECTED:
            if recovered:
                state.phase = Phase.UPRIGHT
            elif down_s >= self.confirm_s and not self._getting_up(state, now):
                state.phase = Phase.CONFIRMED
                return [FallEvent(FallKind.CONFIRMED, track_id, now, down_s)]
        elif state.phase is Phase.CONFIRMED and recovered:
            state.phase = Phase.UPRIGHT
            return [FallEvent(FallKind.RECOVERED, track_id, now, down_s)]
        return []

    def _getting_up(self, state: _TrackState, now: float) -> bool:
        """Upright again, but not yet for ``recover_s``: hold a confirmation until then."""
        return state.upright_since is not None and now - state.upright_since < self.recover_s

    def phase(self, track_id: int) -> Phase | None:
        """Current phase of *track_id*, or ``None`` if unknown."""
        state = self._tracks.get(track_id)
        return None if state is None else state.phase

    def evidence(self, track_id: int) -> Evidence | None:
        """The scorer's verdict on *track_id*'s latest observation, if seen."""
        state = self._tracks.get(track_id)
        return None if state is None else state.evidence

    def reset(self) -> None:
        """Forget every track."""
        self._tracks.clear()
