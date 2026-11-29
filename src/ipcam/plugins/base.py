"""Analysis plugin interface and registry."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

from ipcam.events import Event, Severity
from ipcam.frames import Frame, Key
from ipcam.registry import Registry


@dataclass(frozen=True, slots=True)
class PluginContext:
    """Wiring every plugin instance receives (config options come as kwargs)."""

    camera: str
    camera_name: str
    name: str
    """Instance name from the config (usually the plugin type)."""
    tz: ZoneInfo
    """Household timezone, for schedules such as active hours."""


class Plugin(ABC):
    """Analyses frames of one camera and emits events.

    ``process`` is called for every analysed frame (``analysis_fps``) after
    the detectors ran. It must be fast and must not block; state lives on the
    instance (one instance per camera).

    ``requires`` lists the annotation keys the plugin reads. Startup fails if
    the camera's detectors don't provide them, and frames on which a needed
    detector failed are not passed to :meth:`process`.

    Exception messages end up in ``/cameras`` and the heartbeat, so they must
    never contain secrets (URLs with credentials, tokens).
    """

    requires: ClassVar[tuple[Key[Any], ...]] = ()

    def __init__(self, context: PluginContext) -> None:
        """Store the wiring context."""
        self.context = context

    @abstractmethod
    def process(self, frame: Frame) -> list[Event]:
        """Return events triggered by *frame* (usually none)."""

    def event(  # noqa: PLR0913 - convenience wrapper around Event
        self,
        frame: Frame,
        type_: str,
        severity: Severity,
        title: str,
        *,
        message: str = "",
        data: Mapping[str, Any] | None = None,
        snapshot: bool = True,
        subject: str | None = None,
    ) -> Event:
        """Build an event for this plugin's camera, attaching *frame* as JPEG.

        *subject* (e.g. ``"track:7"``) gives each person their own cooldown.
        """
        return Event(
            camera=self.context.camera,
            plugin=self.context.name,
            type=type_,
            severity=severity,
            title=title,
            message=message,
            data=dict(data or {}),
            snapshot=frame.jpeg() if snapshot else None,
            time=frame.time,
            subject=subject,
        )


plugins: Registry[Plugin] = Registry("plugin", package="ipcam.plugins", group="ipcam.plugins")
