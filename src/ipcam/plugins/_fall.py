"""Fall heuristic: a pure, per-track state machine fed ``(time, tracks)``.

No model or video needed; see docs/architecture/plugins/fall-detection.md.

- **Suspected**: a *sudden* hip drop (by ``drop_fraction`` of the person's
  recent upright height within ``drop_window_s``) followed within
  ``posture_window_s`` by a lying posture (torso near horizontal, or a box
  wider than tall). Sitting down drops the hips but keeps the torso upright;
  lying down slowly drops them over more than ``drop_window_s``.
- **Confirmed**: still not upright ``confirm_s`` after the suspicion.
  Missing detections never reset this timer: a fallen person is often
  occluded or poorly detected, and a track that vanishes keeps its state.
- **Recovered**: upright for ``recover_s`` after a confirmed fall.
  Upright for ``recover_s`` after a suspicion returns quietly to upright.

Thresholds are starting points; they are set from measurements across the
whole clip set, never fitted to one clip (D-014).
"""

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum

import numpy as np

from ipcam.sdk.annotations import Keypoint, Person, Track

HIPS = (Keypoint.LEFT_HIP, Keypoint.RIGHT_HIP)
SHOULDERS = (Keypoint.LEFT_SHOULDER, Keypoint.RIGHT_SHOULDER)
RIGHT_ANGLE_DEG = 90.0
"""Upper bound of a torso angle from vertical."""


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


@dataclass(frozen=True, slots=True)
class Posture:
    """What one detection says about a person's pose."""

    hip_y: float | None
    """Mean confident hip height in pixels (``y`` grows downwards), if visible."""
    torso_angle: float | None
    """Torso angle from vertical, degrees (0 upright, 90 horizontal), if visible."""
    wide: bool
    """Box wider than tall (by the analyser's ``lying_aspect``)."""


@dataclass(slots=True)
class _TrackState:
    phase: Phase = Phase.UPRIGHT
    since: float = 0.0
    """When the current suspicion started."""
    last_seen: float = 0.0
    upright_since: float | None = None
    last_drop: float | None = None
    hips: deque[tuple[float, float]] = field(default_factory=deque)
    heights: deque[tuple[float, float]] = field(default_factory=deque)
    """Recent upright box heights: the person's scale for a drop."""


def _mean_point(person: Person, indices: Sequence[int], min_score: float) -> np.ndarray | None:
    confident = [i for i in indices if person.keypoint_scores[i] >= min_score]
    if not confident:
        return None
    return person.keypoints[confident].mean(axis=0)


class FallAnalyzer:
    """One fall state machine per track id. Pure: time comes from the caller."""

    def __init__(  # noqa: PLR0913 - every threshold is a documented option
        self,
        *,
        drop_fraction: float = 0.3,
        drop_window_s: float = 1.5,
        posture_window_s: float = 3.0,
        lying_angle_deg: float = 60.0,
        upright_angle_deg: float = 30.0,
        lying_aspect: float = 1.0,
        confirm_s: float = 10.0,
        recover_s: float = 3.0,
        height_window_s: float = 10.0,
        forget_s: float = 600.0,
        keypoint_min_score: float = 0.3,
    ) -> None:
        """Configure the heuristic (see the module docstring).

        Args:
            drop_fraction: Hip drop, as a fraction of recent upright height, that counts.
            drop_window_s: The drop must happen within this time (falls are fast).
            posture_window_s: A lying posture must follow the drop within this time.
            lying_angle_deg: Torso at least this far from vertical counts as lying.
            upright_angle_deg: Torso at most this far from vertical counts as upright.
            lying_aspect: A box wider than ``lying_aspect`` x its height counts as lying.
            confirm_s: Down this long after a suspicion confirms the fall.
            recover_s: Upright this long ends a suspicion or a confirmed fall.
            height_window_s: Upright heights are remembered this long.
            forget_s: State of a track unseen this long is dropped.
            keypoint_min_score: Keypoints below this confidence are ignored.

        Raises:
            ValueError: If an option is out of range (the message names it).
        """
        positive = {
            "drop_fraction": drop_fraction,
            "drop_window_s": drop_window_s,
            "posture_window_s": posture_window_s,
            "lying_aspect": lying_aspect,
            "confirm_s": confirm_s,
            "height_window_s": height_window_s,
            "forget_s": forget_s,
        }
        for name, value in positive.items():
            if value <= 0:
                msg = f"{name} must be > 0"
                raise ValueError(msg)
        if recover_s < 0:
            msg = "recover_s must be >= 0"
            raise ValueError(msg)
        if not 0 <= upright_angle_deg < lying_angle_deg <= RIGHT_ANGLE_DEG:
            msg = "need 0 <= upright_angle_deg < lying_angle_deg <= 90"
            raise ValueError(msg)
        if not 0 <= keypoint_min_score <= 1:
            msg = "keypoint_min_score must be within [0, 1]"
            raise ValueError(msg)
        self.drop_fraction = drop_fraction
        self.drop_window_s = drop_window_s
        self.posture_window_s = posture_window_s
        self.lying_angle_deg = lying_angle_deg
        self.upright_angle_deg = upright_angle_deg
        self.lying_aspect = lying_aspect
        self.confirm_s = confirm_s
        self.recover_s = recover_s
        self.height_window_s = height_window_s
        self.forget_s = forget_s
        self.keypoint_min_score = keypoint_min_score
        self._tracks: dict[int, _TrackState] = {}

    # ------------------------------------------------------------------ posture
    def posture(self, person: Person) -> Posture:
        """Hip height, torso angle and box shape of one detection."""
        hips = _mean_point(person, HIPS, self.keypoint_min_score)
        shoulders = _mean_point(person, SHOULDERS, self.keypoint_min_score)
        angle = None
        if hips is not None and shoulders is not None:
            dx, dy = shoulders - hips
            if dx or dy:
                angle = math.degrees(math.atan2(abs(float(dx)), abs(float(dy))))
        return Posture(
            hip_y=None if hips is None else float(hips[1]),
            torso_angle=angle,
            wide=person.width > person.height * self.lying_aspect,
        )

    def is_lying(self, posture: Posture) -> bool:
        """Torso near horizontal, or (torso unknown) a wide box."""
        if posture.torso_angle is not None:
            return posture.torso_angle >= self.lying_angle_deg
        return posture.wide

    def is_upright(self, posture: Posture) -> bool:
        """Torso near vertical in a box taller than wide."""
        return (
            posture.torso_angle is not None
            and posture.torso_angle <= self.upright_angle_deg
            and not posture.wide
        )

    # ------------------------------------------------------------------ updates
    def update(self, now: float, tracks: Sequence[Track]) -> list[FallEvent]:
        """Feed one analysed frame's tracks at monotonic time *now*; return state changes."""
        events: list[FallEvent] = []
        for track in tracks:
            if track.matched:
                state = self._tracks.setdefault(track.track_id, _TrackState(last_seen=now))
                events += self._observe(track.track_id, state, now, track.person)
        for track_id, state in list(self._tracks.items()):
            events += self._advance(track_id, state, now)
            if now - state.last_seen > self.forget_s:
                del self._tracks[track_id]
        return events

    def _observe(
        self, track_id: int, state: _TrackState, now: float, person: Person
    ) -> list[FallEvent]:
        state.last_seen = now
        posture = self.posture(person)
        upright = self.is_upright(posture)
        if upright:
            state.heights.append((now, person.height))
            if state.upright_since is None:
                state.upright_since = now
        else:
            state.upright_since = None
        _expire(state.heights, now - self.height_window_s)
        if posture.hip_y is not None:
            state.hips.append((now, posture.hip_y))
            _expire(state.hips, now - self.drop_window_s)
            if self._dropped(state, posture.hip_y):
                state.last_drop = now
        recent_drop = state.last_drop is not None and now - state.last_drop <= self.posture_window_s
        if state.phase is Phase.UPRIGHT and recent_drop and self.is_lying(posture):
            state.phase, state.since = Phase.SUSPECTED, now
            return [FallEvent(FallKind.SUSPECTED, track_id, now)]
        return []

    def _dropped(self, state: _TrackState, hip_y: float) -> bool:
        if not state.heights:
            return False  # never seen upright: no scale to measure a drop against
        reference = max(height for _, height in state.heights)
        highest = min(y for _, y in state.hips)  # y grows downwards
        return hip_y - highest >= self.drop_fraction * reference

    def _advance(self, track_id: int, state: _TrackState, now: float) -> list[FallEvent]:
        """Time-driven transitions; they happen with or without a detection."""
        recovered = state.upright_since is not None and now - state.upright_since >= self.recover_s
        down_s = now - state.since
        if state.phase is Phase.SUSPECTED:
            if recovered:
                state.phase = Phase.UPRIGHT
                state.last_drop = None
            elif down_s >= self.confirm_s:
                state.phase = Phase.CONFIRMED
                return [FallEvent(FallKind.CONFIRMED, track_id, now, down_s)]
        elif state.phase is Phase.CONFIRMED and recovered:
            state.phase = Phase.UPRIGHT
            state.last_drop = None
            return [FallEvent(FallKind.RECOVERED, track_id, now, down_s)]
        return []

    def phase(self, track_id: int) -> Phase | None:
        """Current phase of *track_id*, or ``None`` if unknown."""
        state = self._tracks.get(track_id)
        return None if state is None else state.phase

    def reset(self) -> None:
        """Forget every track."""
        self._tracks.clear()


def _expire(history: deque[tuple[float, float]], before: float) -> None:
    while history and history[0][0] < before:
        history.popleft()
