"""Events emitted by analysis plugins and delivered by notifiers.

The JSON form (:meth:`Event.to_dict`) is the public ``ipcam.event/v1``
contract consumed by Home Assistant, MQTT subscribers and other tools.
Breaking changes require a new schema version.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import IntEnum
from typing import Any, Self

EVENT_SCHEMA = "ipcam.event/v1"


class Severity(IntEnum):
    """How urgent an event is. Ordered, so filters can use ``>=``."""

    INFO = 20
    WARNING = 30
    CRITICAL = 50

    @classmethod
    def parse(cls, value: object) -> Self:
        """Parse ``"warning"``, ``"CRITICAL"``, ``30`` or a :class:`Severity`."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            try:
                return cls[value.strip().upper()]
            except KeyError:
                pass
        elif isinstance(value, int) and not isinstance(value, bool):
            try:
                return cls(value)
            except ValueError:
                pass
        choices = ", ".join(s.name.lower() for s in cls)
        msg = f"unknown severity {value!r} (expected one of: {choices})"
        raise ValueError(msg)

    def __str__(self) -> str:
        """Lower-case name, as used in config and JSON."""
        return self.name.lower()


def _now() -> datetime:
    return datetime.now(UTC)


def _new_id() -> str:
    return uuid.uuid4().hex


@dataclass(frozen=True, slots=True, kw_only=True)
class Event:
    """Something a plugin observed that people may need to know about."""

    camera: str
    plugin: str
    type: str
    severity: Severity
    title: str
    message: str = ""
    data: Mapping[str, Any] = field(default_factory=dict)
    snapshot: bytes | None = field(default=None, repr=False)
    """JPEG bytes of the frame that triggered the event, if any."""
    time: datetime = field(default_factory=_now)
    id: str = field(default_factory=_new_id)
    subject: str | None = None
    """Who or what the event is about within the plugin (e.g. ``"track:7"``).

    Part of the cooldown key, so one person's alert never suppresses another's.
    ``None`` for events about the camera as a whole.
    """

    def __post_init__(self) -> None:
        """Validate invariants that the type system cannot express."""
        for name in ("camera", "plugin", "type", "title"):
            if not getattr(self, name):
                msg = f"Event.{name} must not be empty"
                raise ValueError(msg)
        if self.time.tzinfo is None:
            msg = "Event.time must be timezone-aware"
            raise ValueError(msg)
        if self.subject is not None and not self.subject:
            msg = "Event.subject must be None or non-empty"
            raise ValueError(msg)

    @property
    def key(self) -> tuple[str, str, str, str | None]:
        """Identity used for cooldowns: ``(camera, plugin, type, subject)``."""
        return (self.camera, self.plugin, self.type, self.subject)

    @property
    def text(self) -> str:
        """Title plus message, for channels that take a single text body."""
        return f"{self.title}\n{self.message}" if self.message else self.title

    def to_dict(self) -> dict[str, Any]:
        """Serialise to the ``ipcam.event/v1`` JSON shape (without snapshot bytes).

        ``subject`` is optional in v1: present only when set.
        """
        out = {
            "schema": EVENT_SCHEMA,
            "id": self.id,
            "time": self.time.astimezone(UTC).isoformat().replace("+00:00", "Z"),
            "camera": self.camera,
            "plugin": self.plugin,
            "type": self.type,
            "severity": str(self.severity),
            "title": self.title,
            "message": self.message,
            "data": dict(self.data),
            "has_snapshot": self.snapshot is not None,
        }
        if self.subject is not None:
            out["subject"] = self.subject
        return out
