"""Frame source interface and registry."""

from abc import ABC, abstractmethod

from ipcam.frames import Frame
from ipcam.registry import Registry


class SourceError(Exception):
    """The source cannot deliver frames (open failed, stream ended, connection lost).

    Messages must not contain URLs: they may embed credentials.
    """


class FrameSource(ABC):
    """Delivers decoded frames of one camera."""

    @abstractmethod
    def read(self, timeout: float) -> Frame | None:
        """Return the next frame, or ``None`` if none arrived within *timeout* seconds.

        Live sources return the *newest* frame, dropping any that arrived while
        the caller was busy. Raises :class:`SourceError` when the source is dead.
        """

    @abstractmethod
    def close(self) -> None:
        """Stop and release the source. Safe to call more than once."""


sources: Registry[FrameSource] = Registry("source", package="ipcam.sources", group="ipcam.sources")
