"""Video frames and the typed annotations detectors attach to them.

A :class:`Frame` is immutable. Detectors return values for typed
:class:`Key` s, and the detector stage returns a *new* frame carrying them::

    motion = frame[MOTION]  # Key[Motion] -> Motion, KeyError if absent
    people = frame.get(PEOPLE, ())  # optional read with a default
"""

import threading
import weakref
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from types import MappingProxyType
from typing import Any, ClassVar, Self, cast, overload

import cv2
import numpy as np

DEFAULT_JPEG_QUALITY = 80


class Key[T]:
    """A typed annotation name, e.g. ``MOTION: Key[Motion] = Key("motion", Motion)``.

    Keys compare by identity. Two live keys with the same *name* are an
    error at creation (normally import) time, so a third-party package
    cannot silently shadow a built-in fact.
    """

    _live: ClassVar[weakref.WeakValueDictionary[str, "Key[Any]"]] = weakref.WeakValueDictionary()
    _lock: ClassVar[threading.Lock] = threading.Lock()

    __slots__ = ("__weakref__", "doc", "name", "type")

    def __init__(self, name: str, type_: type[T], *, doc: str = "") -> None:
        """Declare a key.

        Args:
            name: Unique name, shown in messages (e.g. ``"motion"``).
            type_: Runtime type every value must be an instance of (for
                ``tuple[Person, ...]`` use ``tuple``).
            doc: One-line description for listings and error messages.

        Raises:
            ValueError: If *name* is empty or another live key already uses it.
        """
        if not name:
            msg = "Key name must not be empty"
            raise ValueError(msg)
        with Key._lock:
            if name in Key._live:
                msg = f"annotation key {name!r} is already defined"
                raise ValueError(msg)
            Key._live[name] = self
        self.name = name
        self.type = type_
        self.doc = doc

    def check(self, value: object) -> T:
        """Return *value* if it has this key's type, else raise :class:`TypeError`."""
        if not isinstance(value, self.type):
            msg = (
                f"annotation {self.name!r} must be {self.type.__name__}, got {type(value).__name__}"
            )
            raise TypeError(msg)
        return value

    def __repr__(self) -> str:
        """Render as ``Key('motion', Motion)``."""
        return f"Key({self.name!r}, {self.type.__name__})"


type Annotations = Mapping[Key[Any], object]
"""Values produced by detectors, by key."""

_EMPTY: Annotations = MappingProxyType({})


@dataclass(frozen=True, slots=True, kw_only=True, eq=False)
class Frame:
    """One decoded frame plus the annotations detectors attached on the way."""

    camera: str
    image: np.ndarray
    """BGR, uint8, shape ``(height, width, 3)``."""
    time: datetime
    """Timezone-aware wall-clock capture time."""
    monotonic: float
    """Monotonic capture time in seconds; use for durations, never ``time``."""
    annotations: Annotations = field(default=_EMPTY)
    """Read-only; use :meth:`with_annotations` to add values."""

    def __post_init__(self) -> None:
        """Validate invariants and freeze the annotations."""
        if self.time.tzinfo is None:
            msg = "Frame.time must be timezone-aware"
            raise ValueError(msg)
        for key, value in self.annotations.items():
            key.check(value)
        if not isinstance(self.annotations, MappingProxyType):
            object.__setattr__(self, "annotations", MappingProxyType(dict(self.annotations)))

    @overload
    def get[T](self, key: Key[T]) -> T | None: ...
    @overload
    def get[T, D](self, key: Key[T], default: D) -> T | D: ...
    def get(self, key: Key[Any], default: object = None) -> object:
        """Return the value for *key*, or *default* if no detector provided it."""
        return self.annotations.get(key, default)

    def __getitem__[T](self, key: Key[T]) -> T:
        """Return the value for *key*; raises :class:`KeyError` if absent."""
        try:
            return cast("T", self.annotations[key])
        except KeyError:
            msg = f"frame has no {key.name!r} annotation"
            raise KeyError(msg) from None

    def __contains__(self, key: object) -> bool:
        """Whether a value for *key* is present."""
        return key in self.annotations

    def with_annotations(self, values: Annotations) -> Self:
        """Return a copy with *values* added; existing keys may not be replaced."""
        clash = [k.name for k in values if k in self.annotations]
        if clash:
            msg = f"frame already has annotation(s): {', '.join(sorted(clash))}"
            raise ValueError(msg)
        return replace(self, annotations={**self.annotations, **values})

    def jpeg(self, quality: int = DEFAULT_JPEG_QUALITY) -> bytes:
        """Encode the image as JPEG."""
        ok, buf = cv2.imencode(".jpg", self.image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        if not ok:  # pragma: no cover - OpenCV only fails on invalid images
            msg = "JPEG encoding failed"
            raise ValueError(msg)
        return buf.tobytes()
