"""Detector interface and registry; see docs/architecture/detectors/index.md."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

from ipcam.frames import Annotations, Frame, Key
from ipcam.registry import Registry


@dataclass(frozen=True, slots=True)
class DetectorContext:
    """Wiring every detector instance receives (config options come as kwargs)."""

    camera: str
    camera_name: str
    name: str
    """Instance name from the config (usually the detector type)."""


class Detector(ABC):
    """Turns a frame into facts (annotations); never decides anything.

    Subclasses declare the keys they produce (``provides``) and read
    (``requires``). The runtime orders a camera's detectors so every required
    key is produced earlier, and :meth:`detect` must return exactly the keys
    in ``provides``.
    """

    provides: ClassVar[tuple[Key[Any], ...]] = ()
    requires: ClassVar[tuple[Key[Any], ...]] = ()

    def __init__(self, context: DetectorContext) -> None:
        """Store the wiring context."""
        self.context = context

    @abstractmethod
    def detect(self, frame: Frame) -> Annotations:
        """Return a value for every key in ``provides``.

        *frame* carries every annotation in ``requires``. Time comes from
        the frame (``frame.monotonic``), never from the clock.
        """

    def reset(self) -> None:  # noqa: B027 - optional hook, deliberately a no-op
        """Forget internal state (backgrounds, tracks) after a stream reconnect."""


detectors: Registry[Detector] = Registry(
    "detector", package="ipcam.detectors", group="ipcam.detectors"
)
