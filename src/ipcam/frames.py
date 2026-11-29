"""Video frames as they flow from sources through analysis."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Self

import cv2
import numpy as np

DEFAULT_JPEG_QUALITY = 80


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class Frame:
    """One decoded frame plus the analysis results attached on the way."""

    camera: str
    image: np.ndarray
    """BGR, uint8, shape ``(height, width, 3)``."""
    time: datetime
    """Timezone-aware wall-clock capture time."""
    monotonic: float
    """Monotonic capture time in seconds; use for durations, never ``time``."""
    motion: float = 0.0
    """Fraction of the (downscaled) image that changed, 0..1."""
    moving: bool = False
    """Whether ``motion`` crossed the camera's motion threshold."""

    def __post_init__(self) -> None:
        """Validate invariants."""
        if self.time.tzinfo is None:
            msg = "Frame.time must be timezone-aware"
            raise ValueError(msg)

    def with_motion(self, motion: float, *, moving: bool) -> Self:
        """Return a copy with motion results attached."""
        return replace(self, motion=motion, moving=moving)

    def jpeg(self, quality: int = DEFAULT_JPEG_QUALITY) -> bytes:
        """Encode the image as JPEG."""
        ok, buf = cv2.imencode(".jpg", self.image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:  # pragma: no cover - OpenCV only fails on invalid images
            msg = "JPEG encoding failed"
            raise ValueError(msg)
        return buf.tobytes()
