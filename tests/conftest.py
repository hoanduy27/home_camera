from collections.abc import Callable
from typing import Any

import pytest

from ipcam.events import Event, Severity
from ipcam.notifiers import NotificationError, Notifier


def make_event(**overrides: Any) -> Event:
    fields: dict[str, Any] = {
        "camera": "living_room",
        "plugin": "fall_detection",
        "type": "fall.confirmed",
        "severity": Severity.CRITICAL,
        "title": "Fall detected",
    }
    fields.update(overrides)
    return Event(**fields)


class RecordingNotifier(Notifier):
    """Records sends; fails according to a script of exceptions/None."""

    def __init__(self, script: list[Exception | None] | None = None) -> None:
        self.sent: list[Event] = []
        self.script = list(script or [])
        self.closed = False

    def send(self, event: Event) -> None:
        outcome = self.script.pop(0) if self.script else None
        if outcome is not None:
            raise outcome
        self.sent.append(event)

    def close(self) -> None:
        self.closed = True


def retryable(msg: str = "boom") -> NotificationError:
    return NotificationError(msg, retryable=True)


def fatal(msg: str = "bad request") -> NotificationError:
    return NotificationError(msg, retryable=False)


@pytest.fixture
def event_factory() -> Callable[..., Event]:
    return make_event


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()
