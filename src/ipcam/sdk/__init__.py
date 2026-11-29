"""The stable public API for ipcam components.

Gateways, sources, detectors, plugins and notifiers import only from here;
everything else in ``ipcam`` is internal and may change. Changing this
surface needs a decision record (D-015)::

    from ipcam.sdk import Plugin, PluginContext, Severity, annotations as ann, plugins


    @plugins.register("night_wander")
    class NightWander(Plugin):
        requires = (ann.MOTION,)
"""

from ipcam.detectors.base import Detector, DetectorContext, detectors
from ipcam.events import Event, Severity
from ipcam.frames import Annotations, Frame, Key
from ipcam.gateways.base import MediaGateway, gateways, with_credentials
from ipcam.notifiers.base import HttpNotifier, NotificationError, Notifier, notifiers
from ipcam.plugins.base import Plugin, PluginContext, plugins
from ipcam.registry import Registry, RegistryError
from ipcam.sdk import annotations
from ipcam.sdk.schedule import DailyWindow
from ipcam.sdk.signals import SustainedSignal
from ipcam.sources.base import FrameSource, SourceError, sources

__all__ = [
    "Annotations",
    "DailyWindow",
    "Detector",
    "DetectorContext",
    "Event",
    "Frame",
    "FrameSource",
    "HttpNotifier",
    "Key",
    "MediaGateway",
    "NotificationError",
    "Notifier",
    "Plugin",
    "PluginContext",
    "Registry",
    "RegistryError",
    "Severity",
    "SourceError",
    "SustainedSignal",
    "annotations",
    "detectors",
    "gateways",
    "notifiers",
    "plugins",
    "sources",
    "with_credentials",
]
