"""Test doubles for components: frames, clocks, notifiers and sources."""

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from ipcam.sdk import (
    Annotations,
    Event,
    Frame,
    FrameSource,
    Key,
    Notifier,
    Registry,
    SourceError,
)
from ipcam.sdk.annotations import MOTION, PEOPLE, TRACKS, Motion, Person, Track

FRAME_SHAPE = (120, 160, 3)
"""Default image shape: small, so tests stay fast."""
T0 = datetime.fromisoformat("2026-11-29T08:00:00+00:00")
"""Wall-clock time of monotonic second 0 in :func:`make_frame`."""
FAKE_CLOCK_START = 1000.0
"""Initial reading of :class:`FakeClock`; non-zero so zero can't hide bugs."""


def make_frame(
    mono: float = 0.0,
    *,
    camera: str = "contract-cam",
    time: datetime | None = None,
    image: np.ndarray | None = None,
    annotations: Annotations | None = None,
) -> Frame:
    """A frame at monotonic second *mono*; wall time defaults to ``T0 + mono``."""
    return Frame(
        camera=camera,
        image=image if image is not None else np.zeros(FRAME_SHAPE, np.uint8),
        time=time or T0 + timedelta(seconds=mono),
        monotonic=mono,
        annotations=annotations or {},
    )


STANDING = (
    (0.0, 0.06),  # nose
    (-0.05, 0.04),  # left eye
    (0.05, 0.04),
    (-0.1, 0.06),  # left ear
    (0.1, 0.06),
    (-0.25, 0.2),  # left shoulder
    (0.25, 0.2),
    (-0.35, 0.36),  # left elbow
    (0.35, 0.36),
    (-0.38, 0.5),  # left wrist
    (0.38, 0.5),
    (-0.15, 0.52),  # left hip
    (0.15, 0.52),
    (-0.15, 0.74),  # left knee
    (0.15, 0.74),
    (-0.15, 0.96),  # left ankle
    (0.15, 0.96),
)
"""COCO-17 keypoints of an upright person: ``(x, y)`` offsets as fractions of the
box (``x`` from the centre line in widths, ``y`` from the top in heights)."""


CENTRE = 0.5
"""The middle of the box, as a fraction of its width or height."""
STANDING_POSE = "standing"
LYING_POSE = "lying"


def make_person(
    box: tuple[float, float, float, float],
    *,
    pose: str = STANDING_POSE,
    score: float = 0.9,
    keypoint_score: float = 0.9,
) -> Person:
    """A :class:`Person` with a plausible skeleton filling *box*.

    Args:
        box: ``(x1, y1, x2, y2)`` in frame pixels.
        pose: ``"standing"`` (head at the top) or ``"lying"`` (head at the left,
            body along the box's width).
        score: Person confidence.
        keypoint_score: Confidence of every keypoint.
    """
    x1, y1, x2, y2 = box
    width, height = x2 - x1, y2 - y1
    layout = np.asarray(STANDING, np.float32)
    if pose == STANDING_POSE:
        xs = x1 + width * (CENTRE + layout[:, 0])
        ys = y1 + height * layout[:, 1]
    elif pose == LYING_POSE:
        xs = x1 + width * layout[:, 1]
        ys = y1 + height * (CENTRE + layout[:, 0])
    else:
        msg = f"pose must be 'standing' or 'lying', got {pose!r}"
        raise ValueError(msg)
    return Person(
        box=(x1, y1, x2, y2),
        score=score,
        keypoints=np.stack([xs, ys], axis=1).astype(np.float32),
        keypoint_scores=np.full(len(layout), keypoint_score, np.float32),
    )


_SAMPLE_PERSON = make_person((40.0, 10.0, 80.0, 110.0))

SAMPLES: dict[Key[Any], object] = {
    MOTION: Motion(ratio=0.0, moving=False),
    PEOPLE: (_SAMPLE_PERSON,),
    TRACKS: (
        Track(track_id=1, person=_SAMPLE_PERSON, first_seen=0.0, last_seen=0.0, matched=True),
    ),
}
"""A plausible value per standard key, for frames fed to components in contract tests."""


def sample_annotations(keys: Iterable[Key[Any]]) -> Annotations:
    """Sample values for *keys*.

    Raises:
        LookupError: For a key without a sample; override the contract's
            ``frames()`` to supply your own values.
    """
    unknown = [k.name for k in keys if k not in SAMPLES]
    if unknown:
        msg = f"no sample value for {', '.join(unknown)}; override frames() in your contract test"
        raise LookupError(msg)
    return {k: SAMPLES[k] for k in keys}


class FakeClock:
    """A monotonic clock you advance by hand; ``sleep`` records instead of waiting."""

    def __init__(self, start: float = FAKE_CLOCK_START) -> None:
        """Start at *start* seconds."""
        self.now = start
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        """Current reading."""
        return self.now

    def advance(self, seconds: float) -> None:
        """Move time forward."""
        self.now += seconds

    def sleep(self, seconds: float) -> None:
        """Record the sleep and advance the clock by it."""
        self.sleeps.append(seconds)
        self.now += seconds


class RecordingNotifier(Notifier):
    """Records sent events; fails according to a script of exceptions / ``None``."""

    def __init__(self, script: Sequence[Exception | None] = ()) -> None:
        """Pop one outcome per send: an exception is raised, ``None`` succeeds."""
        self.sent: list[Event] = []
        self.script = list(script)
        self.closed = False

    def send(self, event: Event) -> None:
        """Record *event* or raise the next scripted exception."""
        outcome = self.script.pop(0) if self.script else None
        if outcome is not None:
            raise outcome
        self.sent.append(event)

    def close(self) -> None:
        """Remember that the notifier was closed."""
        self.closed = True


class ScriptedSource(FrameSource):
    """Returns scripted items in order: a frame, ``None`` (timeout) or an exception.

    When the script runs out it raises :class:`SourceError`, like a stream that ended.
    """

    def __init__(self, items: Iterable[Frame | Exception | None]) -> None:
        """Script the reads."""
        self.items = list(items)
        self.closed = False

    def read(self, timeout: float) -> Frame | None:  # noqa: ARG002 - never waits
        """Return or raise the next scripted item."""
        item = self.items.pop(0) if self.items else SourceError("script exhausted")
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        """Remember that the source was closed."""
        self.closed = True


@contextmanager
def registered[F: Callable[..., Any]](
    registry: Registry[Any], name: str, factory: F
) -> Iterator[F]:
    """Register *factory* as *name* for the duration of a ``with`` block (test-only components).

    ::

        with registered(plugins, "probe", ProbePlugin):
            ...
    """
    registry.register(name)(factory)
    try:
        yield factory
    finally:
        registry.unregister(name)
