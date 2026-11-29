"""Contract tests: the rules every component of a kind must follow.

Subclass the contract for your component's kind in a test module whose name
starts with ``Test``, point it at your class, and pytest runs the checks::

    class TestNightWander(PluginContract):
        component = NightWander
        name = "night_wander"

Override ``options()`` for constructor options, and ``frames()`` (plugins,
detectors) or ``events()`` (notifiers) to feed realistic inputs. These
classes need pytest (the ``ipcam[testing]`` extra).

One rule no test can prove: exception messages must never contain secrets
(URLs with credentials, tokens). They reach ``/cameras`` and the heartbeat
service; known secrets are redacted there as a safety net only.
"""

import dataclasses
import inspect
import json
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from ipcam.sdk import (
    Annotations,
    Detector,
    DetectorContext,
    Event,
    Frame,
    FrameSource,
    Key,
    MediaGateway,
    NotificationError,
    Notifier,
    PluginContext,
    Registry,
    RegistryError,
    Severity,
    SourceError,
    detectors,
    gateways,
    notifiers,
    plugins,
    sources,
)
from ipcam.testing.fakes import FRAME_SHAPE, make_frame, sample_annotations

CAMERA = "contract-cam"
"""Camera id used in contexts and frames."""
OTHER_CAMERA = "contract-cam-2"
"""A second camera id, for checks that need two."""
UNKNOWN_OPTION = "surely_not_an_option"
"""An option no component accepts; passing it must fail at construction."""
FRAME_COUNT = 8
"""Frames fed to plugins and detectors by default."""
FRAME_INTERVAL_S = 0.5
"""Spacing of default frames: the default ``analysis_fps`` of 2."""
BLOCK_SIZE = 30
"""Side of the bright square moving through default detector frames (pixels)."""
BLOCK_STEP = 10
"""How far the square moves per frame (pixels)."""
BRIGHT = 220
"""Grey level of the moving square."""
MAX_SOURCE_READS = 1000
"""A finite source must end (raise ``SourceError``) within this many reads."""
READ_TIMEOUT_S = 1.0
"""Timeout passed to ``FrameSource.read``."""
URL_SCHEME_MARK = "://"
"""Present in any URL; must not appear in notifier error messages."""


def _expect(condition: object, message: str) -> None:
    """Fail the contract with *message* unless *condition* holds."""
    if not condition:
        raise AssertionError(message)


def same(a: object, b: object) -> bool:
    """Deep equality that understands NumPy arrays inside dataclasses, tuples and dicts."""
    if isinstance(a, np.ndarray) or isinstance(b, np.ndarray):
        return isinstance(a, np.ndarray) and isinstance(b, np.ndarray) and np.array_equal(a, b)
    if dataclasses.is_dataclass(a) and not isinstance(a, type):
        return type(a) is type(b) and all(
            same(getattr(a, f.name), getattr(b, f.name)) for f in dataclasses.fields(a)
        )
    if isinstance(a, (tuple, list)):
        return (
            isinstance(b, type(a))
            and len(a) == len(b)
            and all(same(x, y) for x, y in zip(a, b, strict=True))
        )
    if isinstance(a, Mapping):
        return isinstance(b, Mapping) and a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


class _Contract:
    """Rules shared by every component kind."""

    registry: ClassVar[Registry[Any]]
    wiring_params: ClassVar[int] = 0
    """Leading positional parameters before the keyword-only options (a context)."""

    component: ClassVar[type]
    """The class under test."""
    name: ClassVar[str]
    """The name it is registered under."""
    invalid_options: ClassVar[Sequence[Mapping[str, object]]] = ()
    """Option sets (merged over ``options()``) that must raise ``ValueError`` naming one key."""

    tmp_path: Any

    @pytest.fixture(autouse=True)
    def _contract_tmp_path(self, tmp_path: Any) -> None:  # noqa: ANN401 - pytest's Path
        """Expose pytest's ``tmp_path`` to ``options()`` and friends."""
        self.tmp_path = tmp_path

    def options(self) -> Mapping[str, object]:
        """Valid constructor options (override when the component needs some)."""
        return {}

    def wiring(self) -> tuple[object, ...]:
        """Positional wiring arguments (a context for detectors and plugins)."""
        return ()

    def create(self, **overrides: object) -> Any:  # noqa: ANN401 - the component's type
        """Create the component through its registry, as the runtime does."""
        return self.registry.create(self.name, *self.wiring(), **{**self.options(), **overrides})

    def test_registered_under_its_name(self) -> None:
        """``registry.get(name)`` returns the class."""
        _expect(
            self.registry.get(self.name) is self.component,
            f"{self.registry.kind} {self.name!r} is not registered as {self.component.__name__}",
        )

    def test_options_are_explicit_keywords(self) -> None:
        """Options are keyword-only and there is no ``*args`` / ``**kwargs``."""
        params = list(inspect.signature(self.component).parameters.values())
        variadic = [p.name for p in params if p.kind in {p.VAR_POSITIONAL, p.VAR_KEYWORD}]
        _expect(not variadic, f"no *args/**kwargs allowed (config typos must fail): {variadic}")
        loose = [p.name for p in params[self.wiring_params :] if p.kind is not p.KEYWORD_ONLY]
        _expect(not loose, f"options must be keyword-only: {loose}")

    def test_unknown_option_is_rejected(self) -> None:
        """A typo in the config fails at construction."""
        with pytest.raises(RegistryError, match=UNKNOWN_OPTION):
            self.create(**{UNKNOWN_OPTION: True})

    def test_invalid_options_raise_value_error_naming_the_option(self) -> None:
        """Each of ``invalid_options`` raises ``ValueError`` mentioning one of its keys."""
        for bad in self.invalid_options:
            with pytest.raises(ValueError) as info:  # noqa: PT011 - message checked below
                self.create(**bad)
            _expect(
                any(key in str(info.value) for key in bad),
                f"error for {bad} should name the option, got: {info.value}",
            )


def _check_keys(owner: str, attr: str, keys: object) -> None:
    if not isinstance(keys, tuple) or not all(isinstance(k, Key) for k in keys):
        msg = f"{owner}.{attr} must be a tuple of Key objects, got {keys!r}"
        raise AssertionError(msg)


class PluginContract(_Contract):
    """Rules for :class:`~ipcam.sdk.Plugin` subclasses."""

    registry = plugins
    wiring_params = 1

    def context(self) -> PluginContext:
        """The context the plugin is created with."""
        return PluginContext(
            camera=CAMERA, camera_name="Contract camera", name=self.name, tz=ZoneInfo("UTC")
        )

    def wiring(self) -> tuple[object, ...]:
        """The plugin context."""
        return (self.context(),)

    def frames(self) -> Sequence[Frame]:
        """Frames to feed, carrying sample values for ``requires``."""
        values = sample_annotations(self.component.requires)
        return [
            make_frame(i * FRAME_INTERVAL_S, camera=CAMERA, annotations=values)
            for i in range(FRAME_COUNT)
        ]

    def _run(self) -> list[tuple[Frame, list[Event]]]:
        plugin = self.create()
        return [(frame, plugin.process(frame)) for frame in self.frames()]

    def test_requires_are_keys(self) -> None:
        """``requires`` is a tuple of annotation keys."""
        _check_keys(self.component.__name__, "requires", self.component.requires)

    def test_process_returns_events_of_this_camera(self) -> None:
        """``process`` returns a list of events for its camera, instance and frame time."""
        for frame, events in self._run():
            _expect(isinstance(events, list), "process() must return a list")
            for event in events:
                _expect(isinstance(event, Event), f"not an Event: {event!r}")
                _expect(event.camera == CAMERA, f"event camera {event.camera!r} != {CAMERA!r}")
                _expect(event.plugin == self.name, f"event plugin {event.plugin!r} != {self.name}")
                _expect(event.time == frame.time, "event time must be the frame's time")

    def test_replays_identically(self) -> None:
        """Same frames, same events: time comes from frames, never the clock."""

        def summary() -> list[tuple[object, ...]]:
            return [
                (e.type, e.severity, e.title, e.message, dict(e.data), e.time)
                for _, events in self._run()
                for e in events
            ]

        first, second = summary(), summary()
        _expect(first == second, f"replay differs:\n{first}\n{second}")


class DetectorContract(_Contract):
    """Rules for :class:`~ipcam.sdk.Detector` subclasses."""

    registry = detectors
    wiring_params = 1

    def context(self) -> DetectorContext:
        """The context the detector is created with."""
        return DetectorContext(camera=CAMERA, camera_name="Contract camera", name=self.name)

    def wiring(self) -> tuple[object, ...]:
        """The detector context."""
        return (self.context(),)

    def frames(self) -> Sequence[Frame]:
        """A bright square moving over a dark scene, with sample values for ``requires``."""
        values = sample_annotations(self.component.requires)
        frames = []
        for i in range(FRAME_COUNT):
            image = np.zeros(FRAME_SHAPE, np.uint8)
            x = i * BLOCK_STEP
            image[BLOCK_STEP : BLOCK_STEP + BLOCK_SIZE, x : x + BLOCK_SIZE] = BRIGHT
            frames.append(
                make_frame(i * FRAME_INTERVAL_S, camera=CAMERA, image=image, annotations=values)
            )
        return frames

    def _outputs(self, detector: Detector) -> list[Annotations]:
        return [detector.detect(frame) for frame in self.frames()]

    def test_declares_keys(self) -> None:
        """``provides`` is a non-empty tuple of keys, ``requires`` a tuple, and they're disjoint."""
        owner = self.component.__name__
        _check_keys(owner, "provides", self.component.provides)
        _check_keys(owner, "requires", self.component.requires)
        _expect(self.component.provides, f"{owner}.provides must not be empty")
        overlap = set(self.component.provides) & set(self.component.requires)
        _expect(not overlap, f"{owner} both provides and requires {overlap}")

    def test_detect_returns_exactly_provides(self) -> None:
        """Every result holds exactly the declared keys, with values of the keys' types."""
        declared = set(self.component.provides)
        for values in self._outputs(self.create()):
            _expect(set(values) == declared, f"returned {set(values)}, declared {declared}")
            for key, value in values.items():
                key.check(value)

    def test_does_not_modify_the_frame(self) -> None:
        """Detectors read frames; they never draw on the shared image."""
        detector = self.create()
        for frame in self.frames():
            before = frame.image.copy()
            detector.detect(frame)
            _expect(np.array_equal(before, frame.image), "detect() modified frame.image")

    def test_status_is_json(self) -> None:
        """``status()`` is a JSON-serialisable mapping, before and after frames."""
        detector = self.create()
        for _ in range(2):
            status = detector.status()
            _expect(isinstance(status, Mapping), "status() must return a mapping")
            try:
                json.dumps(dict(status))
            except TypeError as exc:
                msg = f"status() is not JSON-serialisable: {exc}"
                raise AssertionError(msg) from None
            self._outputs(detector)

    def test_reset_forgets_history(self) -> None:
        """After ``reset()`` a detector behaves like a new one."""
        used = self.create()
        self._outputs(used)
        used.reset()
        _expect(
            same(self._outputs(used), self._outputs(self.create())),
            "outputs after reset() differ from a fresh detector's",
        )


class NotifierContract(_Contract):
    """Rules for :class:`~ipcam.sdk.Notifier` subclasses.

    HTTP notifiers should take a ``client`` option so ``options()`` can pass an
    ``httpx.Client`` with a mock transport; contract tests never touch the network.
    """

    registry = notifiers

    def events(self) -> Sequence[Event]:
        """Events to send: each severity, with and without a snapshot."""
        snapshot = make_frame().jpeg()
        return [
            Event(
                camera=CAMERA,
                plugin="contract",
                type="contract.test",
                severity=severity,
                title=f"Contract test ({severity})",
                message="Sent by the notifier contract test.",
                snapshot=snapshot if with_snapshot else None,
            )
            for severity in Severity
            for with_snapshot in (False, True)
        ]

    def failing(self) -> Notifier | None:
        """A notifier whose delivery fails (e.g. a mock HTTP 500), or ``None`` if it can't fail."""
        return None

    def secrets(self) -> Sequence[str]:
        """Option values that must never appear in error messages (tokens, topics, URLs)."""
        return [str(v) for v in self.options().values() if isinstance(v, str) and v]

    def test_sends_every_kind_of_event(self) -> None:
        """``send`` delivers info / warning / critical events, with and without snapshot."""
        notifier = self.create()
        try:
            for event in self.events():
                notifier.send(event)
        finally:
            notifier.close()

    def test_close_is_idempotent(self) -> None:
        """``close`` may be called twice."""
        notifier = self.create()
        notifier.close()
        notifier.close()

    def test_failures_are_notification_errors_without_secrets(self) -> None:
        """Delivery failures raise ``NotificationError``, never leaking URLs or secrets."""
        notifier = self.failing()
        if notifier is None:
            pytest.skip("this notifier has no failure mode")
        try:
            with pytest.raises(NotificationError) as info:
                notifier.send(self.events()[0])
        finally:
            notifier.close()
        message = str(info.value)
        _expect(URL_SCHEME_MARK not in message, f"error message contains a URL: {message}")
        leaked = [s for s in self.secrets() if s in message]
        _expect(not leaked, "error message contains a secret option value")
        _expect(isinstance(info.value.retryable, bool), "NotificationError.retryable must be set")


class SourceContract(_Contract):
    """Rules for :class:`~ipcam.sdk.FrameSource` subclasses.

    ``options()`` must include ``camera`` and ``url`` (e.g. a short video
    written to ``self.tmp_path``). Set ``finite = False`` for sources that
    never end.
    """

    registry = sources
    finite: ClassVar[bool] = True

    def _frames_until_end(self, source: FrameSource) -> tuple[list[Frame], bool]:
        frames: list[Frame] = []
        for _ in range(MAX_SOURCE_READS):
            try:
                frame = source.read(READ_TIMEOUT_S)
            except SourceError:
                return frames, True
            if frame is not None:
                frames.append(frame)
        return frames, False

    def test_delivers_plain_frames_of_its_camera(self) -> None:
        """Frames are BGR uint8, of this camera, in order, and carry no annotations."""
        source = self.create()
        try:
            frames, ended = self._frames_until_end(source)
        finally:
            source.close()
        camera = self.options()["camera"]
        _expect(frames, "the source delivered no frames")
        for frame in frames:
            _expect(frame.camera == camera, f"frame camera {frame.camera!r} != {camera!r}")
            _expect(frame.image.dtype == np.uint8, "images must be uint8")
            _expect(frame.image.ndim == len(FRAME_SHAPE), "images must be (height, width, 3)")
            _expect(not frame.annotations, "sources must not annotate frames")
        times = [f.monotonic for f in frames]
        _expect(times == sorted(times), "monotonic times must not go backwards")
        if self.finite:
            _expect(
                ended, f"a finite source must raise SourceError within {MAX_SOURCE_READS} reads"
            )

    def test_close_is_idempotent(self) -> None:
        """``close`` may be called twice."""
        source = self.create()
        source.close()
        source.close()


class GatewayContract(_Contract):
    """Rules for :class:`~ipcam.sdk.MediaGateway` subclasses.

    Gateways with an API should take a ``client`` option so ``options()`` can
    inject a mock transport.
    """

    registry = gateways

    def test_stream_urls_differ_per_camera(self) -> None:
        """``stream_url`` returns a distinct string per camera."""
        gateway: MediaGateway = self.create()
        try:
            first, second = gateway.stream_url(CAMERA), gateway.stream_url(OTHER_CAMERA)
        finally:
            gateway.close()
        _expect(isinstance(first, str), "stream_url must return a str")
        _expect(first != second, "two cameras must not share a stream URL")

    def test_is_ready_is_a_bool_or_unknown(self) -> None:
        """``is_ready`` answers ``True``, ``False`` or ``None`` (unknown), never raises."""
        gateway: MediaGateway = self.create()
        try:
            ready = gateway.is_ready(CAMERA)
        finally:
            gateway.close()
        _expect(ready is None or isinstance(ready, bool), f"is_ready returned {ready!r}")

    def test_close_is_idempotent(self) -> None:
        """``close`` may be called twice."""
        gateway: MediaGateway = self.create()
        gateway.close()
        gateway.close()


__all__ = [
    "CAMERA",
    "OTHER_CAMERA",
    "DetectorContract",
    "GatewayContract",
    "NotifierContract",
    "PluginContract",
    "SourceContract",
    "same",
]
