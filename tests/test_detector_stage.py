import logging
from typing import ClassVar

import pytest

from conftest import make_frame
from ipcam.detectors import Detector, DetectorContext
from ipcam.events import Event
from ipcam.frames import Frame, Key
from ipcam.pipeline import CameraStatus, CameraWorker, DetectorStage, WiringError
from ipcam.plugins import Plugin, PluginContext

A = Key("test.stage.a", int)
B = Key("test.stage.b", int)
C = Key("test.stage.c", int)


class Fake(Detector):
    """Provides its keys as ``1 + sum(required values)``; scripted failures."""

    provides: ClassVar = ()
    requires: ClassVar = ()

    def __init__(self, name: str, *, fail: list[Exception | None] | None = None) -> None:
        super().__init__(DetectorContext("cam", "Cam", name))
        self.fail = list(fail or [])
        self.calls = 0
        self.resets = 0

    def detect(self, frame: Frame):
        self.calls += 1
        outcome = self.fail.pop(0) if self.fail else None
        if outcome is not None:
            raise outcome
        total = 1 + sum(frame[k] for k in self.requires)
        return dict.fromkeys(self.provides, total)

    def reset(self) -> None:
        self.resets += 1


def fake(name: str, provides=(), requires=(), **kwargs) -> Fake:
    cls = type(f"Fake_{name}", (Fake,), {"provides": provides, "requires": requires})
    return cls(name, **kwargs)


def names(stage: DetectorStage) -> list[str]:
    return [d.context.name for d in stage.detectors]


# ---------------------------------------------------------------- ordering


def test_orders_by_requirements_keeping_config_order_otherwise():
    c = fake("c", provides=(C,), requires=(B,))
    b = fake("b", provides=(B,), requires=(A,))
    a = fake("a", provides=(A,))
    other = fake("other", provides=(Key("test.stage.other", int),))
    stage = DetectorStage([c, other, b, a])
    assert names(stage) == ["other", "a", "b", "c"]
    assert stage.provides >= {A, B, C}


def test_runs_in_order_and_annotates():
    stage = DetectorStage([fake("b", provides=(B,), requires=(A,)), fake("a", provides=(A,))])
    frame, errors = stage.run(make_frame(moving=None))
    assert (frame[A], frame[B], errors) == (1, 2, [])


def test_empty_stage_passes_frames_through():
    frame = make_frame(moving=None)
    assert DetectorStage([]).run(frame) == (frame, [])


@pytest.mark.parametrize(
    ("detectors", "message"),
    [
        (lambda: [fake("a")], "detector 'a' provides nothing"),
        (
            lambda: [fake("a", provides=(A,)), fake("b", provides=(A,))],
            "detectors 'a' and 'b' both provide 'test.stage.a'",
        ),
        (
            lambda: [fake("b", provides=(B,), requires=(A,))],
            "detector 'b' requires 'test.stage.a', which no configured detector provides",
        ),
        (
            lambda: [
                fake("a", provides=(A,), requires=(B,)),
                fake("b", provides=(B,), requires=(A,)),
            ],
            "detectors 'a', 'b' require each other (cycle)",
        ),
        (lambda: [fake("self", provides=(A,), requires=(A,))], "cycle"),
    ],
)
def test_rejects_bad_wiring(detectors, message):
    with pytest.raises(WiringError, match=message.replace("(", r"\(").replace(")", r"\)")):
        DetectorStage(detectors())


# ---------------------------------------------------------------- failures


def test_failure_drops_keys_skips_dependents_and_recovers(caplog):
    a = fake("a", provides=(A,), fail=[RuntimeError("model gone"), RuntimeError("model gone")])
    b = fake("b", provides=(B,), requires=(A,))
    c = fake("c", provides=(C,))
    stage = DetectorStage([a, b, c])
    with caplog.at_level(logging.INFO):
        first, errors = stage.run(make_frame(moving=None))
        stage.run(make_frame(1, moving=None))
        third, ok = stage.run(make_frame(2, moving=None))
    assert errors == ["detector a: RuntimeError: model gone"]
    assert A not in first
    assert B not in first  # dependent skipped
    assert first[C] == 1  # independent detector still ran
    assert b.calls == 1  # only on the healthy frame
    assert (third[B], ok) == (2, [])
    assert caplog.text.count("detector a: RuntimeError: model gone") == 1  # logged once
    assert "detector a recovered" in caplog.text


class WrongKeys(Detector):
    provides: ClassVar = (A,)

    def __init__(self, result) -> None:
        super().__init__(DetectorContext("cam", "Cam", "wrong"))
        self.result = result

    def detect(self, frame: Frame):
        return self.result


@pytest.mark.parametrize(
    ("result", "message"),
    [
        ({}, "missing: 'test.stage.a'; undeclared: "),
        ({A: 1, B: 2}, "missing: ; undeclared: 'test.stage.b'"),
        ({A: "one"}, "'test.stage.a' must be int, got str"),
    ],
)
def test_wrong_results_are_reported_as_bugs(result, message):
    frame, errors = DetectorStage([WrongKeys(result)]).run(make_frame(moving=None))
    assert A not in frame
    assert len(errors) == 1
    assert message in errors[0]


def test_reset_resets_every_detector():
    a, c = fake("a", provides=(A,)), fake("c", provides=(C,))
    DetectorStage([a, c]).reset()
    assert (a.resets, c.resets) == (1, 1)


# ---------------------------------------------------------------- in the worker


class NeedsA(Plugin):
    requires: ClassVar = (A,)

    def __init__(self) -> None:
        super().__init__(PluginContext("cam", "Cam", "needs-a", tz=None))  # type: ignore[arg-type]
        self.seen: list[int] = []

    def process(self, frame: Frame) -> list[Event]:
        self.seen.append(frame[A])
        return []


def test_worker_skips_plugins_and_reports_last_error_while_a_detector_fails():
    plugin = NeedsA()
    a = fake("a", provides=(A,), fail=[ValueError("bad input")])
    worker = CameraWorker(
        CameraStatus(camera="cam", name="Cam", plugins=["needs-a"]),
        open_source=lambda: None,  # type: ignore[arg-type, return-value]
        plugins=[plugin],
        detectors=DetectorStage([a]),
        dispatch=lambda e: None,  # type: ignore[arg-type, return-value]
    )
    assert worker.analyze(make_frame(0, moving=None))
    assert worker.status.last_error == "detector a: ValueError: bad input"
    assert plugin.seen == []
    worker.analyze(make_frame(1, moving=None))
    assert worker.status.last_error is None
    assert plugin.seen == [1]


def test_worker_keeps_a_newer_stream_error():
    a = fake("a", provides=(A,), fail=[ValueError("bad input")])
    worker = CameraWorker(
        CameraStatus(camera="cam", name="Cam", plugins=[]),
        open_source=lambda: None,  # type: ignore[arg-type, return-value]
        plugins=[],
        detectors=DetectorStage([a]),
        dispatch=lambda e: None,  # type: ignore[arg-type, return-value]
    )
    worker.analyze(make_frame(0, moving=None))
    worker.status.last_error = "stream ended"  # set by the source in between
    worker.analyze(make_frame(1, moving=None))
    assert worker.status.last_error == "stream ended"


# ---------------------------------------------------------------- persistent failure


class Clock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now


class Crashes(Plugin):
    def __init__(self, failures: int) -> None:
        super().__init__(PluginContext("cam", "Cam", "crashy", tz=None))  # type: ignore[arg-type]
        self.failures = failures

    def process(self, frame: Frame) -> list[Event]:
        if self.failures:
            self.failures -= 1
            raise RuntimeError("plugin bug")
        return []


def analysing(clock: Clock, *, plugins=(), detectors=()) -> CameraWorker:
    return CameraWorker(
        CameraStatus(camera="cam", name="Cam", plugins=[]),
        open_source=lambda: None,  # type: ignore[arg-type, return-value]
        plugins=plugins,
        detectors=DetectorStage(list(detectors)),
        dispatch=lambda e: None,  # type: ignore[arg-type, return-value]
        monotonic=clock,
    )


def feed(worker: CameraWorker, clock: Clock, seconds: list[float]) -> list[float | None]:
    """Analyse one frame at each second; return failing_for() after each."""
    out = []
    for s in seconds:
        clock.now = 500.0 + s
        worker.analyze(make_frame(s, moving=None))
        out.append(worker.status.failing_for(clock.now))
    return out


def test_persistent_detector_failure_is_timed_and_cleared_on_recovery():
    clock = Clock()
    a = fake("a", provides=(A,), fail=[RuntimeError("boom")] * 3)
    worker = analysing(clock, detectors=[a])
    assert feed(worker, clock, [0, 1, 2, 3]) == [0.0, 1.0, 2.0, None]
    assert worker.status.last_error is None


def test_persistent_plugin_failure_is_timed_and_reported():
    clock = Clock()
    worker = analysing(clock, plugins=[Crashes(failures=2)])
    assert feed(worker, clock, [0, 1]) == [0.0, 1.0]
    assert worker.status.last_error == "plugin crashy: RuntimeError: plugin bug"
    assert feed(worker, clock, [2]) == [None]
    assert worker.status.last_error is None


def test_detector_and_plugin_errors_are_combined():
    clock = Clock()
    a = fake("a", provides=(A,), fail=[RuntimeError("boom")])
    worker = analysing(clock, plugins=[Crashes(failures=1)], detectors=[a])
    feed(worker, clock, [0])
    assert worker.status.last_error == (
        "detector a: RuntimeError: boom; plugin crashy: RuntimeError: plugin bug"
    )


def test_failing_for_never_negative():
    status = CameraStatus(camera="c", name="C", plugins=[], failing_since_monotonic=10.0)
    assert status.failing_for(5.0) == 0.0


# ---------------------------------------------------------------- status and redaction


class Reporting(Fake):
    def status(self):
        return {"calls": self.calls}


class BrokenStatus(Fake):
    def status(self):
        raise RuntimeError("status bug")


def test_stage_collects_detector_status_and_contains_status_bugs():
    ok = type("R", (Reporting,), {"provides": (A,)})("ok")
    bad = type("S", (BrokenStatus,), {"provides": (B,)})("bad")
    plain = fake("plain", provides=(C,))
    stage = DetectorStage([ok, bad, plain], clock=iter(range(100)).__next__)
    no_timing = {"ms_mean": None, "ms_p95": None}
    assert stage.status()["plain"] == no_timing
    stage.run(make_frame(moving=None))
    timing = {"ms_mean": 1000.0, "ms_p95": 1000.0}  # each detect took one fake second
    assert stage.status() == {
        "ok": {"calls": 1, **timing},
        "bad": {"error": "RuntimeError", **timing},
        "plain": timing,
    }


def test_stage_reports_rolling_mean_and_p95():
    ticks = []
    for duration_ms in [*[10] * 18, 100, 200]:  # 20 frames, two slow ones
        start = len(ticks) * 1.0
        ticks += [start, start + duration_ms / 1000]
    stage = DetectorStage([fake("a", provides=(A,))], clock=iter(ticks).__next__)
    for s in range(20):
        stage.run(make_frame(s, moving=None))
    timing = stage.timing("a")
    assert timing["ms_mean"] == 24.0  # (18 * 10 + 100 + 200) / 20
    assert timing["ms_p95"] == 105.0  # numpy's linear interpolation between 100 and 200


SECRET = "fake-secret-password-123"  # not a real credential


def test_last_error_is_redacted():
    clock = Clock()
    leaky = fake("a", provides=(A,), fail=[RuntimeError(f"rtsp://user:{SECRET}@cam failed")])
    worker = CameraWorker(
        CameraStatus(camera="cam", name="Cam", plugins=[]),
        open_source=lambda: None,  # type: ignore[arg-type, return-value]
        plugins=[],
        detectors=DetectorStage([leaky]),
        dispatch=lambda e: None,  # type: ignore[arg-type, return-value]
        monotonic=clock,
        secrets=[SECRET, "short"],
    )
    worker.analyze(make_frame(0, moving=None))
    assert SECRET not in worker.status.last_error
    assert worker.status.last_error == "detector a: RuntimeError: rtsp://***@cam failed"
    worker._disconnected(f"lost {SECRET}")
    assert worker.status.last_error == "lost ***"
