"""Per-camera worker threads: read frames, run detectors and plugins, dispatch."""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np

from ipcam.detectors import Detector
from ipcam.dispatcher import DispatchResult
from ipcam.events import Event
from ipcam.frames import Annotations, Frame, Key
from ipcam.logs import MIN_SECRET_LENGTH, redact
from ipcam.plugins import Plugin
from ipcam.sources import FrameSource, SourceError

logger = logging.getLogger(__name__)

READ_TIMEOUT_S = 1.0
TIMING_WINDOW = 100
"""Analysed frames each detector's timing statistics cover."""
TIMING_PERCENTILE = 95
"""Reported as ``ms_p95``: the slow end of a detector's cost."""
MS_PER_S = 1000.0
MS_DECIMALS = 2


class WiringError(ValueError):
    """A camera's detectors and plugins don't fit together (checked at startup)."""


def _names(keys: Sequence[Key[Any]]) -> str:
    return ", ".join(repr(k.name) for k in keys)


class DetectorStage:
    """A camera's detectors in dependency order; adds their annotations to frames.

    Built once at startup: :meth:`__init__` rejects detectors that provide
    nothing, two detectors providing the same key, requirements no detector
    provides, and cycles. At run time a detector that raises, or returns
    other keys than it declared, is logged and its keys are absent for that
    frame; detectors that need them are skipped, and the camera keeps running.
    """

    def __init__(
        self,
        detectors: Sequence[Detector],
        *,
        clock: Callable[[], float] = time.perf_counter,
        timing_window: int | None = TIMING_WINDOW,
    ) -> None:
        """Order *detectors* (by instance name in messages) so requirements come first.

        *clock* times each ``detect`` call (seconds); the mean and 95th
        percentile over the last *timing_window* frames (``None``: all of them,
        for replays) appear in :meth:`status` as ``ms_mean`` / ``ms_p95``.

        Raises:
            WiringError: If the detectors cannot be ordered (see class docstring).
        """
        providers: dict[Key[Any], Detector] = {}
        for det in detectors:
            if not det.provides:
                msg = f"detector {det.context.name!r} provides nothing"
                raise WiringError(msg)
            for key in det.provides:
                other = providers.setdefault(key, det)
                if other is not det:
                    msg = (
                        f"detectors {other.context.name!r} and {det.context.name!r} "
                        f"both provide {key.name!r}"
                    )
                    raise WiringError(msg)
        for det in detectors:
            missing = [k for k in det.requires if k not in providers]
            if missing:
                msg = (
                    f"detector {det.context.name!r} requires {_names(missing)}, "
                    "which no configured detector provides"
                )
                raise WiringError(msg)
        self.detectors = _topological(detectors, providers)
        self.provides: frozenset[Key[Any]] = frozenset(providers)
        self._failing: dict[str, str] = {}
        self._clock = clock
        self._timings: dict[str, deque[float]] = {
            d.context.name: deque(maxlen=timing_window) for d in self.detectors
        }

    def run(self, frame: Frame) -> tuple[Frame, list[str]]:
        """Return *frame* with every detector's annotations, plus this frame's errors."""
        errors: list[str] = []
        for det in self.detectors:
            if not all(k in frame for k in det.requires):
                continue  # an upstream detector failed; it was reported already
            values = self._detect(det, frame)
            if values is None:
                errors.append(self._failing[det.context.name])
                continue
            frame = frame.with_annotations(values)
        return frame, errors

    def _detect(self, det: Detector, frame: Frame) -> Annotations | None:
        name = det.context.name
        started = self._clock()
        try:
            values = det.detect(frame)
            self._timings[name].append(self._clock() - started)
            _check_result(det, values)
        except Exception as exc:
            error = f"detector {name}: {type(exc).__name__}: {exc}"
            if self._failing.get(name) != error:
                logger.exception("camera %s: %s", det.context.camera, error)
            self._failing[name] = error
            return None
        if self._failing.pop(name, None) is not None:
            logger.info("camera %s: detector %s recovered", det.context.camera, name)
        return values

    def reset(self) -> None:
        """Reset every detector (after a reconnect)."""
        for det in self.detectors:
            det.reset()

    def status(self) -> dict[str, dict[str, object]]:
        """Every detector's :meth:`~Detector.status` by instance name.

        A ``status()`` that raises shows as ``{"error": "<type>"}``.
        """
        out: dict[str, dict[str, object]] = {}
        for det in self.detectors:
            name = det.context.name
            try:
                out[name] = dict(det.status())
            except Exception as exc:  # noqa: BLE001 - a status bug must not stop analysis
                out[name] = {"error": type(exc).__name__}
            out[name].update(self.timing(name))
        return out

    def timing(self, name: str) -> dict[str, float | None]:
        """Rolling ``ms_mean`` / ``ms_p95`` of detector *name* (``None`` before its first frame)."""
        samples = self._timings[name]
        if not samples:
            return {"ms_mean": None, "ms_p95": None}
        ms = np.asarray(samples) * MS_PER_S
        return {
            "ms_mean": round(float(ms.mean()), MS_DECIMALS),
            "ms_p95": round(float(np.percentile(ms, TIMING_PERCENTILE)), MS_DECIMALS),
        }


def _check_result(det: Detector, values: Annotations) -> None:
    """Raise if *values* doesn't hold exactly ``det.provides`` with the right types."""
    declared = set(det.provides)
    if set(values) != declared:
        missing = [k for k in det.provides if k not in values]
        extra = [k for k in values if k not in declared]
        msg = f"returned wrong keys (missing: {_names(missing)}; undeclared: {_names(extra)})"
        raise WiringError(msg)
    for key, value in values.items():
        key.check(value)


def _topological(
    detectors: Sequence[Detector], providers: dict[Key[Any], Detector]
) -> tuple[Detector, ...]:
    """Kahn's algorithm, keeping the configured order among independent detectors."""
    pending = list(detectors)
    done: list[Detector] = []
    while pending:
        ready = next(
            (d for d in pending if all(providers[k] in done for k in d.requires)),
            None,
        )
        if ready is None:
            names = ", ".join(repr(d.context.name) for d in pending)
            msg = f"detectors {names} require each other (cycle)"
            raise WiringError(msg)
        pending.remove(ready)
        done.append(ready)
    return tuple(done)


@dataclass
class CameraStatus:
    """Live state of one camera worker (read by the API and the heartbeat)."""

    camera: str
    name: str
    plugins: list[str]
    detectors: dict[str, dict[str, object]] = field(default_factory=dict)
    """Each detector's latest ``status()``, by instance name, in run order."""
    connected: bool = False
    frames_analyzed: int = 0
    last_frame_time: datetime | None = None
    last_frame_monotonic: float | None = None
    last_error: str | None = None
    reconnects: int = 0
    failing_since_monotonic: float | None = None
    """When analysis (a detector or plugin) started failing on every frame; ``None`` if healthy."""

    def frame_age(self, now_monotonic: float) -> float | None:
        """Seconds since the last analysed frame, or ``None`` if none yet."""
        if self.last_frame_monotonic is None:
            return None
        return max(0.0, now_monotonic - self.last_frame_monotonic)

    def failing_for(self, now_monotonic: float) -> float | None:
        """Seconds analysis has failed on every frame, or ``None`` if the last frame was clean."""
        if self.failing_since_monotonic is None:
            return None
        return max(0.0, now_monotonic - self.failing_since_monotonic)


@dataclass
class EventRecord:
    """An emitted event plus what happened to it."""

    event: Event
    delivered: tuple[str, ...]
    failed: dict[str, str]
    suppressed: bool

    def to_dict(self) -> dict[str, Any]:
        """JSON form: the ``ipcam.event/v1`` fields plus delivery outcome."""
        return {
            **self.event.to_dict(),
            "delivered": list(self.delivered),
            "failed": dict(self.failed),
            "suppressed": self.suppressed,
        }


@dataclass
class EventLog:
    """Thread-safe ring buffer of recent events, newest last."""

    size: int = 100
    _items: deque[EventRecord] = field(init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        """Create the bounded buffer."""
        self._items = deque(maxlen=self.size)

    def add(self, event: Event, result: DispatchResult) -> None:
        """Record *event* and its dispatch *result*."""
        record = EventRecord(event, result.delivered, dict(result.failed), result.suppressed)
        with self._lock:
            self._items.append(record)

    def recent(self, limit: int) -> list[EventRecord]:
        """Up to *limit* most recent records, newest first."""
        with self._lock:
            return list(reversed(self._items))[:limit]


class CameraWorker:
    """Runs one camera: (re)connect, throttle to ``analysis_fps``, analyse, dispatch.

    A crashing detector or plugin is logged and skipped for that frame; it
    never stops the camera, but while every analysed frame has a failure the
    status records since when (``failing_since_monotonic``), so the heartbeat
    and ``/health`` report it. Lost streams reconnect with exponential backoff.
    """

    def __init__(  # noqa: PLR0913 - wiring
        self,
        status: CameraStatus,
        *,
        open_source: Callable[[], FrameSource],
        plugins: Sequence[Plugin],
        detectors: DetectorStage,
        dispatch: Callable[[Event], DispatchResult],
        on_event: Callable[[Event, DispatchResult], None] | None = None,
        analysis_fps: float = 2.0,
        backoff_initial_s: float = 1.0,
        backoff_max_s: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
        secrets: Collection[str] = (),
    ) -> None:
        """Wire a worker; nothing runs until :meth:`start`.

        *secrets* (config values from the environment) are masked in
        ``last_error``, which reaches the API and the heartbeat service.
        """
        if analysis_fps <= 0:
            msg = "analysis_fps must be > 0"
            raise ValueError(msg)
        self.status = status
        self._open_source = open_source
        self._plugins = list(plugins)
        self._detectors = detectors
        self._monotonic = monotonic
        self._secrets = [s for s in secrets if len(s) >= MIN_SECRET_LENGTH]
        self._analysis_error: str | None = None
        self._dispatch = dispatch
        self._on_event = on_event
        self._interval = 1.0 / analysis_fps
        self._backoff_initial = backoff_initial_s
        self._backoff_max = backoff_max_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest: Frame | None = None
        self._latest_lock = threading.Lock()
        self._last_analyzed: float | None = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Start the worker thread."""
        self._thread = threading.Thread(
            target=self.run, name=f"camera-{self.status.camera}", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 10.0) -> None:
        """Ask the worker to stop and wait for it."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    @property
    def stopping(self) -> bool:
        """Whether :meth:`stop` was called."""
        return self._stop.is_set()

    def latest_frame(self) -> Frame | None:
        """The most recently analysed frame (for snapshots)."""
        with self._latest_lock:
            return self._latest

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        """Connect/read/analyse until stopped."""
        delay = self._backoff_initial
        while not self._stop.is_set():
            try:
                source = self._open_source()
            except (SourceError, OSError) as exc:
                self._disconnected(str(exc) if isinstance(exc, SourceError) else type(exc).__name__)
                self._stop.wait(delay)
                delay = min(delay * 2, self._backoff_max)
                continue
            try:
                self.status.connected = True
                self.status.last_error = None
                self._detectors.reset()
                while not self._stop.is_set():
                    frame = source.read(READ_TIMEOUT_S)
                    if frame is not None and self.analyze(frame):
                        delay = self._backoff_initial  # healthy again
            except SourceError as exc:
                self._disconnected(str(exc))
                self._stop.wait(delay)
                delay = min(delay * 2, self._backoff_max)
            finally:
                source.close()
        self.status.connected = False

    def _disconnected(self, error: str) -> None:
        error = redact(error, self._secrets)
        if self.status.connected or self.status.last_error != error:
            logger.warning("camera %s: %s", self.status.camera, error)
        self.status.connected = False
        self.status.last_error = error
        self.status.reconnects += 1

    def analyze(self, frame: Frame) -> bool:
        """Analyse *frame* unless throttled; return whether it was analysed."""
        if (
            self._last_analyzed is not None
            and frame.monotonic - self._last_analyzed < self._interval
        ):
            return False
        self._last_analyzed = frame.monotonic
        frame, errors = self._detectors.run(frame)
        with self._latest_lock:
            self._latest = frame
        status = self.status
        status.frames_analyzed += 1
        status.last_frame_time = frame.time
        status.last_frame_monotonic = self._monotonic()
        status.detectors = self._detectors.status()

        for plugin in self._plugins:
            if not all(k in frame for k in plugin.requires):
                continue  # a detector it needs failed on this frame
            try:
                events = plugin.process(frame)
            except Exception as exc:
                logger.exception("camera %s: plugin %s failed", status.camera, plugin.context.name)
                errors.append(f"plugin {plugin.context.name}: {type(exc).__name__}: {exc}")
                continue
            for event in events:
                self._emit(event)
        self._report_analysis_errors(errors, status.last_frame_monotonic)
        return True

    def _report_analysis_errors(self, errors: list[str], now: float) -> None:
        """Show analysis failures as ``last_error`` and track since when they last.

        A clean frame clears both (``last_error`` only if it is still ours).
        """
        if errors:
            self._analysis_error = self.status.last_error = redact("; ".join(errors), self._secrets)
            if self.status.failing_since_monotonic is None:
                self.status.failing_since_monotonic = now
            return
        self.status.failing_since_monotonic = None
        if self._analysis_error is not None:
            if self.status.last_error == self._analysis_error:
                self.status.last_error = None
            self._analysis_error = None

    def _emit(self, event: Event) -> None:
        try:
            result = self._dispatch(event)
        except Exception:  # dispatcher bugs must not kill the camera
            logger.exception("camera %s: dispatch failed for %s", self.status.camera, event.type)
            return
        if self._on_event is not None:
            self._on_event(event, result)
