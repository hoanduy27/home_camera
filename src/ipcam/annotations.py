"""Standard annotation vocabulary: the facts built-in detectors produce.

Plugins read these from a :class:`~ipcam.frames.Frame`; contributors may
define further keys in their own packages. ``PEOPLE`` and ``TRACKS`` arrive
with the pose and tracker detectors (M3).
"""

from dataclasses import dataclass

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
