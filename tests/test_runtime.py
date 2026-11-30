import cv2
import numpy as np
import pytest

from conftest import make_event, make_frame
from ipcam import runtime
from ipcam.annotations import MOTION
from ipcam.config import ConfigError, parse_config
from ipcam.dispatcher import Dispatcher, Route
from ipcam.frames import Key
from ipcam.notifiers.log import LogNotifier
from ipcam.registry import RegistryError
from ipcam.runtime import Runtime, _missing_message


def config(cameras: dict | None = None, **extra):
    data = {
        "version": 1,
        "timezone": "Asia/Bangkok",
        "notifiers": {"log": {"type": "log"}},
        "cameras": cameras or {},
        **extra,
    }
    return parse_config(data, {})


@pytest.fixture
def video(tmp_path) -> str:
    path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    for _ in range(3):
        writer.write(np.zeros((48, 64, 3), np.uint8))
    writer.release()
    return str(path)


# ---------------------------------------------------------------- building


def test_builds_workers_plugins_and_context():
    rt = Runtime(
        config(
            {
                "livingroom": {
                    "name": "Living room",
                    "detectors": {
                        "motion": {"threshold": 30},
                        "off": {"type": "motion", "enabled": False},
                    },
                    "plugins": {
                        "first_activity": {"window": "06:00-11:00"},
                        "quick-check": {"type": "inactivity", "minutes": 5},
                        "off": {"type": "inactivity", "enabled": False},
                    },
                },
                "kitchen": {},
                "garage": {"enabled": False},
            },
            gateway={"type": "static", "urls": {"livingroom": "a", "kitchen": "b"}},
        )
    )
    assert list(rt.workers) == ["livingroom", "kitchen"]
    living = rt.workers["livingroom"]
    assert living.status.name == "Living room"
    assert living.status.plugins == ["first_activity", "quick-check"]
    assert list(living.status.detectors) == ["motion"]
    (motion,) = living._detectors.detectors
    assert motion.threshold == 30
    assert (motion.context.camera, motion.context.camera_name) == ("livingroom", "Living room")
    assert rt.workers["kitchen"].status.name == "kitchen"
    plugin = living._plugins[1]
    assert type(plugin).__name__ == "Inactivity"
    assert plugin.limit_s == 300
    assert str(plugin.context.tz) == "Asia/Bangkok"
    assert rt.heartbeat is None
    rt.stop()


def test_source_url_overrides_gateway_and_opens(video):
    rt = Runtime(config({"clip": {"source": {"url": video, "live": False}}}))
    source = rt.workers["clip"]._open_source()
    assert source.read(0).camera == "clip"
    source.close()
    rt.stop()


def test_mediamtx_gateway_urls_carry_the_read_login():
    rt = Runtime(
        config(
            {"livingroom": {}},
            gateway={"type": "mediamtx", "username": "reader", "password": "pw"},
        )
    )
    assert rt.gateway.stream_url("livingroom") == "rtsp://reader:pw@mediamtx:8554/livingroom"
    rt.stop()


@pytest.mark.parametrize(
    ("cameras", "extra", "message"),
    [
        ({}, {"gateway": {"type": "nope"}}, "gateway: unknown gateway 'nope'"),
        ({}, {"gateway": {"type": "static", "bogus": 1}}, "gateway: invalid options"),
        (
            {"c": {"source": {"url": "x", "type": "nope"}}},
            {},
            "cameras.c.source: unknown source 'nope'",
        ),
        (
            {"c": {"source": {"url": "x"}, "plugins": {"nope": {}}}},
            {},
            "cameras.c.plugins.nope: unknown plugin 'nope'",
        ),
        (
            {"c": {"source": {"url": "x"}, "plugins": {"inactivity": {"minuts": 5}}}},
            {},
            "cameras.c.plugins.inactivity: invalid options",
        ),
        (
            {"c": {"source": {"url": "x"}, "plugins": {"inactivity": {"minutes": 0}}}},
            {},
            "cameras.c.plugins.inactivity: minutes",
        ),
        (
            {"c": {"source": {"url": "x"}, "detectors": {"nope": {}}}},
            {},
            "cameras.c.detectors.nope: unknown detector 'nope'",
        ),
        (
            {"c": {"source": {"url": "x"}, "detectors": {"motion": {"treshold": 5}}}},
            {},
            "cameras.c.detectors.motion: invalid options",
        ),
        (
            {"c": {"source": {"url": "x"}, "detectors": {"motion": {"threshold": 0}}}},
            {},
            "cameras.c.detectors.motion: threshold",
        ),
        (
            {
                "c": {
                    "source": {"url": "x"},
                    "detectors": {"a": {"type": "motion"}, "b": {"type": "motion"}},
                }
            },
            {},
            "cameras.c.detectors: detectors 'a' and 'b' both provide 'motion'",
        ),
    ],
)
def test_component_errors_name_their_config_path(cameras, extra, message):
    with pytest.raises(ConfigError, match=message):
        Runtime(config(cameras, **extra))


def test_heartbeat_built_when_url_set():
    rt = Runtime(config(heartbeat={"url": "https://hc.example/ping-uuid", "interval_s": 30}))
    assert rt.heartbeat is not None
    assert rt.heartbeat.interval_s == 30
    rt.stop()


def test_gateway_ready():
    no_gateway = Runtime(config())
    assert no_gateway.gateway_ready("x") is None
    static = Runtime(config(gateway={"type": "static", "urls": {}}))
    assert static.gateway_ready("x") is None


def test_dispatch_records_events_and_validates_only():
    rt = Runtime(config())
    result = rt.dispatch(make_event(), force=True, only=["log"])
    assert result.delivered == ("log",)
    assert rt.events.recent(1)[0].delivered == ("log",)
    with pytest.raises(ValueError, match="unknown notifier"):
        rt.dispatch(make_event(), only=["nope"])


def test_injected_dispatcher_is_used():
    dispatcher = Dispatcher([Route("custom", LogNotifier())])
    rt = Runtime(config(), dispatcher=dispatcher)
    assert rt.dispatcher is dispatcher


def test_start_and_stop(tmp_path):
    rt = Runtime(
        config(
            {"missing": {"source": {"url": str(tmp_path / "none.mp4"), "live": False}}},
            heartbeat={"url": "https://hc.example/ping-uuid"},
            gateway={"type": "static", "urls": {}},
        )
    )
    rt.start()
    rt.stop()
    assert all(w.stopping for w in rt.workers.values())
    assert rt.heartbeat._client.is_closed


def test_statuses_and_analysis_through_runtime():
    rt = Runtime(config({"c": {"source": {"url": "x"}}}))
    rt.workers["c"].analyze(make_frame())
    (status,) = rt.statuses()
    assert status.frames_analyzed == 1
    rt.stop()


def test_plugin_without_its_detector_fails_naming_the_providers():
    with pytest.raises(ConfigError) as info:
        Runtime(config({"c": {"source": {"url": "x"}, "plugins": {"inactivity": {}}}}))
    message = str(info.value)
    assert "cameras.c.plugins.inactivity requires 'motion' (provided by: motion)" in message
    assert "`detectors:`" in message


def test_disabled_detector_does_not_satisfy_a_plugin():
    cam = {
        "source": {"url": "x"},
        "detectors": {"motion": {"enabled": False}},
        "plugins": {"inactivity": {}},
    }
    with pytest.raises(ConfigError, match="requires 'motion'"):
        Runtime(config({"c": cam}))


def test_providers_of_skips_broken_entry_points(monkeypatch):
    real_get = runtime.detectors.get

    def get(name):
        if name == "broken":
            raise RegistryError("cannot import")
        return real_get(name)

    monkeypatch.setattr(runtime.detectors, "names", lambda: ["broken", "motion"])
    monkeypatch.setattr(runtime.detectors, "get", get)
    assert runtime.providers_of(MOTION) == ["motion"]


def test_missing_key_without_any_provider():
    key = Key("test.nobody", int)
    assert "(provided by: none installed)" in _missing_message("here", [key])


def test_worker_events_reach_the_event_log_and_the_hook():
    seen = []
    cam = {"c": {"source": {"url": "x"}}}
    plain, hooked = Runtime(config(cam)), Runtime(config(cam), on_event=lambda e, r: seen.append(e))
    for rt in (plain, hooked):
        result = rt.dispatcher.dispatch(make_event(), force=True)
        rt.workers["c"]._on_event(make_event(), result)
        assert len(rt.events.recent(10)) == 1
        rt.stop()
    assert len(seen) == 1
