"""Per-camera worker threads: read frames, detect motion, run plugins, dispatch."""

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ipcam.dispatcher import DispatchResult
from ipcam.events import Event
from ipcam.frames import Frame
from ipcam.motion import MotionDetector
from ipcam.plugins import Plugin
from ipcam.sources import FrameSource, SourceError

logger = logging.getLogger(__name__)

READ_TIMEOUT_S = 1.0


@dataclass
class CameraStatus:
    """Live state of one camera worker (read by the API and the heartbeat)."""

    camera: str
    name: str
    plugins: list[str]
    connected: bool = False
    frames_analyzed: int = 0
    last_frame_time: datetime | None = None
    last_frame_monotonic: float | None = None
    last_motion_time: datetime | None = None
    last_error: str | None = None
    reconnects: int = 0

    def frame_age(self, now_monotonic: float) -> float | None:
        """Seconds since the last analysed frame, or ``None`` if none yet."""
        if self.last_frame_monotonic is None:
            return None
        return max(0.0, now_monotonic - self.last_frame_monotonic)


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

    A crashing plugin is logged and skipped for that frame; it never stops the
    camera. Lost streams reconnect with exponential backoff.
    """

    def __init__(  # noqa: PLR0913 - wiring
        self,
        status: CameraStatus,
        *,
        open_source: Callable[[], FrameSource],
        plugins: Sequence[Plugin],
        motion: MotionDetector,
        dispatch: Callable[[Event], DispatchResult],
        on_event: Callable[[Event, DispatchResult], None] | None = None,
        analysis_fps: float = 2.0,
        backoff_initial_s: float = 1.0,
        backoff_max_s: float = 60.0,
    ) -> None:
        """Wire a worker; nothing runs until :meth:`start`."""
        if analysis_fps <= 0:
            msg = "analysis_fps must be > 0"
            raise ValueError(msg)
        self.status = status
        self._open_source = open_source
        self._plugins = list(plugins)
        self._motion = motion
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
                self._motion.reset()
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
        ratio = self._motion.update(frame.image)
        frame = frame.with_motion(ratio, moving=self._motion.is_moving(ratio))
        with self._latest_lock:
            self._latest = frame
        status = self.status
        status.frames_analyzed += 1
        status.last_frame_time = frame.time
        status.last_frame_monotonic = time.monotonic()
        if frame.moving:
            status.last_motion_time = frame.time

        for plugin in self._plugins:
            try:
                events = plugin.process(frame)
            except Exception:
                logger.exception("camera %s: plugin %s failed", status.camera, plugin.context.name)
                continue
            for event in events:
                self._emit(event)
        return True

    def _emit(self, event: Event) -> None:
        try:
            result = self._dispatch(event)
        except Exception:  # dispatcher bugs must not kill the camera
            logger.exception("camera %s: dispatch failed for %s", self.status.camera, event.type)
            return
        if self._on_event is not None:
            self._on_event(event, result)
