"""The testing kit: fakes work, and every contract rejects a component that breaks it."""

import itertools
from typing import ClassVar

import numpy as np
import pytest

from ipcam import testing
from ipcam.sdk import (
    Detector,
    Event,
    Frame,
    FrameSource,
    Key,
    MediaGateway,
    NotificationError,
    Notifier,
    Plugin,
    Severity,
    SourceError,
    detectors,
    gateways,
    notifiers,
    plugins,
    sources,
)
from ipcam.sdk.annotations import MOTION, Keypoint, Motion
from ipcam.testing import same

# ---------------------------------------------------------------- fakes


def test_make_frame_defaults_and_annotations():
    frame = testing.make_frame(2.5, annotations={MOTION: Motion(0.1, moving=False)})
    assert frame.camera == testing.CAMERA
    assert frame.image.shape == testing.FRAME_SHAPE
    assert (frame.time - testing.T0).total_seconds() == 2.5
    assert frame[MOTION].ratio == 0.1
    assert not testing.make_frame().annotations


def test_sample_annotations():
    assert testing.sample_annotations([MOTION]) == {MOTION: testing.SAMPLES[MOTION]}
    with pytest.raises(LookupError, match=r"no sample value for test\.kit\.unknown"):
        testing.sample_annotations([Key("test.kit.unknown", int)])


def test_fake_clock():
    clock = testing.FakeClock()
    start = clock()
    clock.advance(2)
    clock.sleep(3)
    assert clock() == start + 5
    assert clock.sleeps == [3]


def test_recording_notifier_scripts_failures():
    notifier = testing.RecordingNotifier([NotificationError("down", retryable=True), None])
    event = Event(camera="c", plugin="p", type="t", severity=Severity.INFO, title="x")
    with pytest.raises(NotificationError):
        notifier.send(event)
    notifier.send(event)
    notifier.close()
    assert notifier.sent == [event]
    assert notifier.closed


def test_scripted_source():
    frame = testing.make_frame()
    source = testing.ScriptedSource([frame, None, SourceError("lost")])
    assert source.read(1) is frame
    assert source.read(1) is None
    with pytest.raises(SourceError, match="lost"):
        source.read(1)
    with pytest.raises(SourceError, match="exhausted"):
        source.read(1)
    source.close()
    assert source.closed


@pytest.mark.parametrize(
    ("a", "b", "equal"),
    [
        (np.zeros(3), np.zeros(3), True),
        (np.zeros(3), np.ones(3), False),
        (np.zeros(3), [0, 0, 0], False),
        (Motion(0.1, moving=True), Motion(0.1, moving=True), True),
        (Motion(0.1, moving=True), Motion(0.2, moving=True), False),
        ((1, np.ones(2)), (1, np.ones(2)), True),
        ((1, 2), (1,), False),
        ((1, 2), [1, 2], False),
        ({"a": np.ones(1)}, {"a": np.ones(1)}, True),
        ({"a": 1}, {"b": 1}, False),
        ({"a": 1}, 1, False),
        (3, 3, True),
    ],
)
def test_same(a, b, equal):
    assert same(a, b) is equal


# ---------------------------------------------------------------- contracts catch violations
#
# Each broken component is registered under a unique name, then one contract
# check is run directly and must fail.

_names = itertools.count()


def run(contract_cls, component, registry, check: str, **attrs) -> None:
    name = f"kit-broken-{next(_names)}"
    with testing.registered(registry, name, component):
        contract = type("Probe", (contract_cls,), {"component": component, "name": name, **attrs})()
        contract.tmp_path = None
        getattr(contract, check)()
    assert name not in registry.names()


KIT_KEY = Key("test.kit.value", int)


class GoodPlugin(Plugin):
    def __init__(self, context, *, level: int = 1) -> None:
        super().__init__(context)
        if level < 0:
            raise ValueError("bad value")  # does not name the option

    def process(self, frame: Frame) -> list[Event]:
        return []


class KwargsPlugin(GoodPlugin):
    def __init__(self, context, **options) -> None:
        super().__init__(context)


class PositionalPlugin(GoodPlugin):
    def __init__(self, context, level: int = 1) -> None:
        super().__init__(context)


class WrongEventPlugin(GoodPlugin):
    def process(self, frame: Frame) -> list[Event]:
        return [
            Event(
                camera="elsewhere",
                plugin=self.context.name,
                type="t",
                severity=Severity.INFO,
                title="x",
                time=frame.time,
            )
        ]


class NotAListPlugin(GoodPlugin):
    def process(self, frame: Frame):
        return ()


class ClockPlugin(GoodPlugin):
    calls = itertools.count()

    def process(self, frame: Frame) -> list[Event]:
        return [self.event(frame, f"t{next(self.calls)}", Severity.INFO, "x", snapshot=False)]


class BadRequiresPlugin(GoodPlugin):
    requires: ClassVar = ["motion"]


@pytest.mark.parametrize(
    ("component", "check", "attrs"),
    [
        (KwargsPlugin, "test_options_are_explicit_keywords", {}),
        (PositionalPlugin, "test_options_are_explicit_keywords", {}),
        (
            GoodPlugin,
            "test_invalid_options_raise_value_error_naming_the_option",
            {"invalid_options": ({"level": -1},)},
        ),
        (WrongEventPlugin, "test_process_returns_events_of_this_camera", {}),
        (NotAListPlugin, "test_process_returns_events_of_this_camera", {}),
        (ClockPlugin, "test_replays_identically", {}),
        (BadRequiresPlugin, "test_requires_are_keys", {}),
    ],
)
def test_plugin_contract_catches(component, check, attrs):
    with pytest.raises(AssertionError):
        run(testing.PluginContract, component, plugins, check, **attrs)


def test_unregistered_component_fails():
    probe = type(
        "Probe", (testing.PluginContract,), {"component": GoodPlugin, "name": "first_activity"}
    )()
    with pytest.raises(AssertionError, match="not registered"):
        probe.test_registered_under_its_name()


def test_unknown_option_check_needs_explicit_options():
    with pytest.raises(BaseException):  # noqa: B017, PT011 - pytest's "DID NOT RAISE" Failed
        run(testing.PluginContract, KwargsPlugin, plugins, "test_unknown_option_is_rejected")


class GoodDetector(Detector):
    provides: ClassVar = (KIT_KEY,)

    def __init__(self, context) -> None:
        super().__init__(context)
        self.count = 0

    def detect(self, frame: Frame):
        self.count += 1
        return {KIT_KEY: self.count}

    def reset(self) -> None:
        self.count = 0


class NoResetDetector(GoodDetector):
    def reset(self) -> None:
        pass


class ExtraKeyDetector(GoodDetector):
    def detect(self, frame: Frame):
        return {KIT_KEY: 1, MOTION: Motion(0.0, moving=False)}


class WrongTypeDetector(GoodDetector):
    def detect(self, frame: Frame):
        return {KIT_KEY: "one"}


class DrawingDetector(GoodDetector):
    def detect(self, frame: Frame):
        frame.image[0, 0] = 255
        return super().detect(frame)


class EmptyDetector(GoodDetector):
    provides: ClassVar = ()


class SelfFeedingDetector(GoodDetector):
    requires: ClassVar = (KIT_KEY,)


@pytest.mark.parametrize(
    ("component", "check"),
    [
        (NoResetDetector, "test_reset_forgets_history"),
        (ExtraKeyDetector, "test_detect_returns_exactly_provides"),
        (DrawingDetector, "test_does_not_modify_the_frame"),
        (EmptyDetector, "test_declares_keys"),
    ],
)
def test_detector_contract_catches(component, check):
    with pytest.raises(AssertionError):
        run(testing.DetectorContract, component, detectors, check)


def test_detector_contract_checks_value_types():
    with pytest.raises(TypeError, match="must be int"):
        run(
            testing.DetectorContract,
            WrongTypeDetector,
            detectors,
            "test_detect_returns_exactly_provides",
        )


def test_detector_contract_rejects_providing_what_it_requires():
    probe_frames = [testing.make_frame(annotations={KIT_KEY: 1})]
    with pytest.raises(AssertionError, match="both provides and requires"):
        run(
            testing.DetectorContract,
            SelfFeedingDetector,
            detectors,
            "test_declares_keys",
            frames=lambda self: probe_frames,
        )


def test_good_detector_passes():
    for check in (
        "test_reset_forgets_history",
        "test_detect_returns_exactly_provides",
        "test_does_not_modify_the_frame",
        "test_declares_keys",
    ):
        run(testing.DetectorContract, GoodDetector, detectors, check)


LEAKY_TOKEN = "fake-leaky-token"  # not a real credential


class LeakyNotifier(Notifier):
    def __init__(self, *, token: str = LEAKY_TOKEN, url_in_error: bool = False) -> None:
        self.token, self.url_in_error = token, url_in_error

    def send(self, event: Event) -> None:
        if self.url_in_error:
            raise NotificationError("POST https://example.invalid failed", retryable=True)
        msg = f"rejected token {self.token}"
        raise NotificationError(msg, retryable=False)


@pytest.mark.parametrize("url_in_error", [False, True])
def test_notifier_contract_catches_leaks(url_in_error):
    with pytest.raises(AssertionError):
        run(
            testing.NotifierContract,
            LeakyNotifier,
            notifiers,
            "test_failures_are_notification_errors_without_secrets",
            options=lambda self: {"token": "fake-leaky-token"},
            failing=lambda self: LeakyNotifier(url_in_error=url_in_error),
        )


class WrongErrorNotifier(LeakyNotifier):
    def send(self, event: Event) -> None:
        raise RuntimeError("boom")


def test_notifier_contract_requires_notification_error():
    with pytest.raises(RuntimeError):
        run(
            testing.NotifierContract,
            WrongErrorNotifier,
            notifiers,
            "test_failures_are_notification_errors_without_secrets",
            failing=lambda self: WrongErrorNotifier(),
        )


class EndlessSource(FrameSource):
    def __init__(self, *, camera: str, url: str) -> None:
        self.camera = camera

    def read(self, timeout: float) -> Frame | None:
        return testing.make_frame(camera=self.camera)

    def close(self) -> None:
        pass


class SilentSource(EndlessSource):
    def read(self, timeout: float) -> Frame | None:
        raise SourceError("ended")


class BackwardsSource(EndlessSource):
    def __init__(self, *, camera: str, url: str) -> None:
        super().__init__(camera=camera, url=url)
        self.t = 10.0

    def read(self, timeout: float) -> Frame | None:
        self.t -= 1
        if self.t < 0:
            raise SourceError("ended")
        return None if self.t == 5 else testing.make_frame(self.t, camera=self.camera)


SOURCE_OPTIONS = {"options": lambda self: {"camera": "kit", "url": "x"}}


@pytest.mark.parametrize("component", [EndlessSource, SilentSource, BackwardsSource])
def test_source_contract_catches(component):
    with pytest.raises(AssertionError):
        run(
            testing.SourceContract,
            component,
            sources,
            "test_delivers_plain_frames_of_its_camera",
            **SOURCE_OPTIONS,
        )


def test_endless_source_passes_when_declared_infinite():
    run(
        testing.SourceContract,
        EndlessSource,
        sources,
        "test_delivers_plain_frames_of_its_camera",
        finite=False,
        **SOURCE_OPTIONS,
    )


class SharedUrlGateway(MediaGateway):
    def __init__(self) -> None:
        pass

    def stream_url(self, camera: str) -> str:
        return "rtsp://same"


class WeirdReadyGateway(SharedUrlGateway):
    def stream_url(self, camera: str) -> str:
        return f"rtsp://{camera}"

    def is_ready(self, camera: str):
        return "yes"


@pytest.mark.parametrize(
    ("component", "check"),
    [
        (SharedUrlGateway, "test_stream_urls_differ_per_camera"),
        (WeirdReadyGateway, "test_is_ready_is_a_bool_or_unknown"),
    ],
)
def test_gateway_contract_catches(component, check):
    with pytest.raises(AssertionError):
        run(testing.GatewayContract, component, gateways, check)


class NotJsonStatusDetector(GoodDetector):
    def status(self):
        return {"when": object()}


class NotMappingStatusDetector(GoodDetector):
    def status(self):
        return ["x"]


@pytest.mark.parametrize("component", [NotJsonStatusDetector, NotMappingStatusDetector])
def test_detector_contract_checks_status(component):
    with pytest.raises(AssertionError, match="status"):
        run(testing.DetectorContract, component, detectors, "test_status_is_json")


def test_make_person_poses():
    standing = testing.make_person((0.0, 0.0, 40.0, 100.0))
    lying = testing.make_person((0.0, 0.0, 100.0, 40.0), pose="lying")
    nose, ankle = Keypoint.NOSE, Keypoint.LEFT_ANKLE
    assert standing.keypoints[nose][1] < standing.keypoints[ankle][1]  # head above feet
    assert lying.keypoints[nose][0] < lying.keypoints[ankle][0]  # head left of feet
    assert abs(lying.keypoints[nose][1] - lying.keypoints[ankle][1]) < 10
    with pytest.raises(ValueError, match="pose must be"):
        testing.make_person((0.0, 0.0, 1.0, 1.0), pose="sitting")
