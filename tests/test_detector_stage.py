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
    assert worker.status.last_motion_time is None  # no MOTION annotation at all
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
