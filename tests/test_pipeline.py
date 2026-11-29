import logging

import numpy as np
import pytest

from conftest import make_event, make_frame
from ipcam.annotations import MOTION
from ipcam.detectors import DetectorContext
from ipcam.detectors.motion import MotionDetector
from ipcam.dispatcher import DispatchResult
from ipcam.events import Event, Severity
from ipcam.frames import Frame
from ipcam.pipeline import CameraStatus, CameraWorker, DetectorStage, EventLog
from ipcam.plugins import Plugin, PluginContext
from ipcam.sources import FrameSource, SourceError

# ---------------------------------------------------------------- helpers


class ScriptedSource(FrameSource):
    """Returns the scripted items in order: Frame, None (timeout) or an exception."""

    def __init__(self, items) -> None:
        self.items = list(items)
        self.closed = False

    def read(self, timeout: float) -> Frame | None:
        item = self.items.pop(0) if self.items else SourceError("script exhausted")
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


class FakeStop:
    """Stands in for the worker's stop Event: records backoff waits, stops after N."""

    def __init__(self, stop_after_waits: int) -> None:
        self.waits: list[float] = []
        self.stop_after = stop_after_waits
        self.flag = False

    def is_set(self) -> bool:
        return self.flag

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        if len(self.waits) >= self.stop_after:
            self.flag = True
        return self.flag

    def set(self) -> None:
        self.flag = True


class RecordingPlugin(Plugin):
    def __init__(self, name: str = "rec", *, emit_on_motion: bool = False) -> None:
        super().__init__(PluginContext("cam", "Cam", name, tz=None))  # type: ignore[arg-type]
        self.frames: list[Frame] = []
        self.emit_on_motion = emit_on_motion

    def process(self, frame: Frame) -> list[Event]:
        self.frames.append(frame)
        if self.emit_on_motion and frame[MOTION].moving:
            return [self.event(frame, "test.motion", Severity.INFO, "moved", snapshot=False)]
        return []


class CrashingPlugin(Plugin):
    def __init__(self) -> None:
        super().__init__(PluginContext("cam", "Cam", "crash", tz=None))  # type: ignore[arg-type]

    def process(self, frame: Frame) -> list[Event]:
        msg = "plugin bug"
        raise RuntimeError(msg)


def ok_result(event: Event) -> DispatchResult:
    return DispatchResult(event=event, delivered=("log",))


def motion_stage() -> DetectorStage:
    return DetectorStage([MotionDetector(DetectorContext("cam", "Cam", "motion"))])


def worker(
    *, sources=(), plugins=(), dispatch=ok_result, on_event=None, detectors=None, **kwargs
) -> CameraWorker:
    queue = list(sources)

    def open_source() -> FrameSource:
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return CameraWorker(
        CameraStatus(camera="cam", name="Cam", plugins=[p.context.name for p in plugins]),
        open_source=open_source,
        plugins=plugins,
        detectors=detectors if detectors is not None else motion_stage(),
        dispatch=dispatch,
        on_event=on_event,
        **kwargs,
    )


def still(mono: float) -> Frame:
    return make_frame(mono, moving=None, image=np.full((120, 160, 3), 30, np.uint8))


def person(mono: float) -> Frame:
    image = np.full((120, 160, 3), 30, np.uint8)
    image[20:100, 40:80] = 220
    return make_frame(mono, moving=None, image=image)


# ---------------------------------------------------------------- status / event log


def test_frame_age():
    status = CameraStatus(camera="c", name="C", plugins=[])
    assert status.frame_age(100.0) is None
    status.last_frame_monotonic = 90.0
    assert status.frame_age(100.0) == 10.0
    assert status.frame_age(80.0) == 0.0  # never negative


def test_event_log_newest_first_and_bounded():
    log = EventLog(size=3)
    events = [make_event(title=f"e{i}") for i in range(5)]
    for e in events:
        log.add(e, DispatchResult(event=e, delivered=("log",), failed={"ntfy": "HTTP 500"}))
    recent = log.recent(10)
    assert [r.event.title for r in recent] == ["e4", "e3", "e2"]
    assert [r.event.title for r in log.recent(1)] == ["e4"]
    record = recent[0].to_dict()
    assert record["schema"] == "ipcam.event/v1"
    assert record["delivered"] == ["log"]
    assert record["failed"] == {"ntfy": "HTTP 500"}
    assert record["suppressed"] is False


# ---------------------------------------------------------------- analyze


def test_rejects_non_positive_fps():
    with pytest.raises(ValueError, match="analysis_fps"):
        worker(analysis_fps=0)


def test_analyze_throttles_to_analysis_fps():
    w = worker(analysis_fps=2)  # one frame per 0.5 s
    assert [w.analyze(still(t)) for t in (0.0, 0.2, 0.49, 0.5, 0.9, 1.0)] == [
        True,
        False,
        False,
        True,
        False,
        True,
    ]
    assert w.status.frames_analyzed == 3


def test_analyze_attaches_motion_and_updates_status():
    plugin = RecordingPlugin()
    w = worker(plugins=[plugin])
    assert w.latest_frame() is None
    w.analyze(still(0))
    w.analyze(person(1))
    assert [f[MOTION].moving for f in plugin.frames] == [False, True]
    assert plugin.frames[1][MOTION].ratio > 0.05
    assert w.latest_frame() is plugin.frames[1]
    assert w.status.last_motion_time == plugin.frames[1].time
    assert w.status.last_frame_time == plugin.frames[1].time
    assert w.status.last_frame_monotonic is not None


def test_events_are_dispatched_and_reported():
    dispatched, reported = [], []

    def dispatch(event: Event) -> DispatchResult:
        dispatched.append(event)
        return ok_result(event)

    w = worker(
        plugins=[RecordingPlugin(emit_on_motion=True)],
        dispatch=dispatch,
        on_event=lambda e, r: reported.append((e, r.delivered)),
    )
    w.analyze(still(0))
    w.analyze(person(1))
    assert [e.type for e in dispatched] == ["test.motion"]
    assert reported == [(dispatched[0], ("log",))]


def test_crashing_plugin_does_not_stop_others(caplog):
    healthy = RecordingPlugin()
    w = worker(plugins=[CrashingPlugin(), healthy])
    with caplog.at_level(logging.ERROR):
        assert w.analyze(still(0))
    assert len(healthy.frames) == 1
    assert "plugin crash failed" in caplog.text


def test_dispatch_failure_is_contained(caplog):
    def broken(event: Event) -> DispatchResult:
        msg = "dispatcher bug"
        raise RuntimeError(msg)

    w = worker(plugins=[RecordingPlugin(emit_on_motion=True)], dispatch=broken)
    w.analyze(still(0))
    with caplog.at_level(logging.ERROR):
        assert w.analyze(person(1))
    assert "dispatch failed for test.motion" in caplog.text


# ---------------------------------------------------------------- run loop


def run_sync(w: CameraWorker, stop_after_waits: int) -> FakeStop:
    stop = FakeStop(stop_after_waits)
    w._stop = stop  # drive the loop synchronously, recording backoff waits
    w.run()
    return stop


def test_open_failures_back_off_exponentially_up_to_max():
    failures = [SourceError("cannot open stream for camera 'cam'")] * 5
    w = worker(sources=failures, backoff_initial_s=1, backoff_max_s=5)
    stop = run_sync(w, stop_after_waits=5)
    assert stop.waits == [1, 2, 4, 5, 5]
    assert w.status.connected is False
    assert w.status.reconnects == 5
    assert w.status.last_error == "cannot open stream for camera 'cam'"


def test_os_errors_on_open_are_reported_by_type_only():
    w = worker(sources=[ConnectionRefusedError("rtsp://user:pass@host refused")])
    run_sync(w, stop_after_waits=1)
    assert w.status.last_error == "ConnectionRefusedError"


def test_analysed_frames_reset_the_backoff():
    source = ScriptedSource([still(0), None, still(1), SourceError("stream ended")])
    w = worker(sources=[SourceError("boom"), source], backoff_initial_s=1)
    stop = run_sync(w, stop_after_waits=2)
    assert stop.waits == [1, 1]  # second wait is back at the initial delay
    assert source.closed
    assert w.status.frames_analyzed == 2
    assert w.status.last_error == "stream ended"


def test_lost_stream_without_frames_keeps_backing_off():
    sources = [ScriptedSource([SourceError("ended")]), ScriptedSource([SourceError("ended")])]
    w = worker(sources=sources, backoff_initial_s=1)
    stop = run_sync(w, stop_after_waits=2)
    assert stop.waits == [1, 2]


def test_repeated_identical_errors_are_logged_once(caplog):
    w = worker(sources=[SourceError("down")] * 3)
    with caplog.at_level(logging.WARNING):
        run_sync(w, stop_after_waits=3)
    assert caplog.text.count("camera cam: down") == 1


def test_start_and_stop_threaded():
    source = ScriptedSource([still(i * 0.5) for i in range(1000)])
    w = worker(sources=[source])
    w.start()
    w.stop(timeout=5)
    assert w.stopping
    assert not w._thread.is_alive()
    assert source.closed
    assert w.status.connected is False


def test_stop_before_start_is_safe():
    w = worker()
    w.stop()
    assert w.stopping


def test_events_dispatch_without_on_event_callback():
    dispatched = []
    w = worker(
        plugins=[RecordingPlugin(emit_on_motion=True)],
        dispatch=lambda e: dispatched.append(e) or ok_result(e),
    )
    w.analyze(still(0))
    w.analyze(person(1))
    assert [e.type for e in dispatched] == ["test.motion"]
