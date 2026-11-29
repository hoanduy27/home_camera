"""Notifier that writes events to the application log."""

import logging

from ipcam.events import Event, Severity
from ipcam.notifiers.base import Notifier, notifiers

_LEVELS = {
    Severity.INFO: logging.INFO,
    Severity.WARNING: logging.WARNING,
    Severity.CRITICAL: logging.CRITICAL,
}


@notifiers.register("log")
class LogNotifier(Notifier):
    """Log each event; useful as a baseline route and for debugging."""

    def __init__(self, *, logger: str = "ipcam.alerts") -> None:
        """Log to the logger named *logger*."""
        self._logger = logging.getLogger(logger)

    def send(self, event: Event) -> None:
        """Log *event* at a level matching its severity."""
        self._logger.log(
            _LEVELS[event.severity],
            "[%s] %s/%s %s: %s",
            event.severity,
            event.camera,
            event.plugin,
            event.type,
            event.title,
        )
