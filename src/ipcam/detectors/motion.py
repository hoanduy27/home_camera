"""``motion``: frame-difference motion against a slowly adapting background."""

import math
from collections.abc import Mapping

import cv2
import numpy as np

from ipcam.sdk import Annotations, Detector, DetectorContext, Frame, detectors
from ipcam.sdk.annotations import MOTION, Box, Motion

GREY_LEVELS = 256
"""8-bit grey levels; a difference threshold lies within ``1..GREY_LEVELS - 1``."""
MIN_WIDTH = 16
"""Narrower downscaled frames carry too little detail to compare."""
_COLOUR_NDIM = 3
"""Number of axes of a colour image: ``(height, width, channels)``."""


@detectors.register("motion")
class MotionDetector(Detector):
    """Measure how much of each frame differs from a running-average background.

    Frames are downscaled and blurred first, so sensor noise and compression
    artefacts do not count as motion. The background adapts slowly
    (``learning_rate``), absorbing gradual light changes while a person moving
    still stands out. Provides :data:`~ipcam.annotations.MOTION`.
    """

    provides = (MOTION,)

    def __init__(  # noqa: PLR0913 - keyword-only options from config
        self,
        context: DetectorContext,
        *,
        threshold: int = 25,
        min_area: float = 0.002,
        width: int = 320,
        blur: int = 5,
        learning_rate: float = 0.05,
    ) -> None:
        """Configure the detector.

        Args:
            context: Camera and instance names.
            threshold: Per-pixel grey-level difference (1-255) that counts as changed.
            min_area: Fraction of changed pixels at which the frame counts as moving.
            width: Width frames are downscaled to before comparison.
            blur: Gaussian blur kernel size (odd; 0 or 1 disables blurring).
            learning_rate: How fast the background adapts (0..1).

        Raises:
            ValueError: If an option is out of range (the message names it).
        """
        super().__init__(context)
        if not 0 < threshold < GREY_LEVELS:
            msg = f"threshold must be within 1..{GREY_LEVELS - 1}"
            raise ValueError(msg)
        if not 0 < min_area <= 1:
            msg = "min_area must be within (0, 1]"
            raise ValueError(msg)
        if width < MIN_WIDTH:
            msg = f"width must be at least {MIN_WIDTH}"
            raise ValueError(msg)
        if blur < 0:
            msg = "blur must be >= 0"
            raise ValueError(msg)
        if not 0 < learning_rate <= 1:
            msg = "learning_rate must be within (0, 1]"
            raise ValueError(msg)
        self.threshold = threshold
        self.min_area = min_area
        self.width = width
        self.blur = blur if blur % 2 == 1 else blur + 1
        self.learning_rate = learning_rate
        self._background: np.ndarray | None = None
        self._last: Motion | None = None
        self._last_moving: str | None = None

    def _prepare(self, image: np.ndarray) -> np.ndarray:
        height = max(1, round(image.shape[0] * self.width / image.shape[1]))
        small = cv2.resize(image, (self.width, height), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if small.ndim == _COLOUR_NDIM else small
        if self.blur > 1:
            gray = cv2.GaussianBlur(gray, (self.blur, self.blur), 0)
        return gray

    def measure(self, image: np.ndarray) -> Motion:
        """Compare *image* with the background, then learn it (no motion on a first frame)."""
        gray = self._prepare(image)
        if self._background is None or self._background.shape != gray.shape:
            self._background = gray.astype(np.float32)
            return Motion(ratio=0.0, moving=False)
        changed = cv2.absdiff(gray, cv2.convertScaleAbs(self._background)) > self.threshold
        ratio = float(np.count_nonzero(changed)) / changed.size
        cv2.accumulateWeighted(gray, self._background, self.learning_rate)
        scale = (image.shape[1] / gray.shape[1], image.shape[0] / gray.shape[0])
        return Motion(ratio=ratio, moving=ratio >= self.min_area, mask_bbox=_bbox(changed, scale))

    def detect(self, frame: Frame) -> Annotations:
        """See :meth:`Detector.detect`."""
        motion = self.measure(frame.image)
        self._last = motion
        if motion.moving:
            self._last_moving = frame.time.isoformat()
        return {MOTION: motion}

    def status(self) -> Mapping[str, object]:
        """Latest ratio and whether it moved, plus when it last saw motion (ISO time)."""
        return {
            "ratio": None if self._last is None else self._last.ratio,
            "moving": None if self._last is None else self._last.moving,
            "last_moving": self._last_moving,
        }

    def reset(self) -> None:
        """Forget the background (e.g. after a reconnect)."""
        self._background = None


def _bbox(mask: np.ndarray, scale: tuple[float, float]) -> Box | None:
    """Bounding box of the true pixels of *mask*, scaled by ``(sx, sy)`` to frame pixels."""
    if not mask.any():
        return None
    x, y, w, h = cv2.boundingRect(mask.astype(np.uint8))
    sx, sy = scale
    return (
        math.floor(x * sx),
        math.floor(y * sy),
        math.ceil((x + w) * sx),
        math.ceil((y + h) * sy),
    )
