import logging
import time

import httpx
import pytest

from ipcam.heartbeat import Heartbeat
from ipcam.pipeline import CameraStatus

PING_URL = "https://hc-ping.example/fake-uuid-0000"


class Clock:
    def __init__(self, now: float = 1000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class Pings:
    def __init__(self, status: int = 200, exc: Exception | None = None) -> None:
        self.status, self.exc = status, exc
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.exc:
            raise self.exc
        return httpx.Response(self.status)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def cam(
    name: str, last_frame: float | None, error: str | None = None, failing_since=None
) -> CameraStatus:
    return CameraStatus(
        camera=name,
        name=name,
        plugins=[],
        last_frame_monotonic=last_frame,
        last_error=error,
        failing_since_monotonic=failing_since,
    )


def heartbeat(statuses, pings: Pings, clock: Clock, **kwargs) -> Heartbeat:
    return Heartbeat(
        url=PING_URL + "/",
        statuses=lambda: statuses,
        max_frame_age_s=60,
        client=pings.client(),
        monotonic=clock,
        **kwargs,
    )


def after_grace(clock: Clock) -> None:
    clock.now += 61


@pytest.mark.parametrize("kwargs", [{"interval_s": 0}, {"max_frame_age_s": -1}])
def test_rejects_non_positive_settings(kwargs):
    with pytest.raises(ValueError, match="must be > 0"):
        Heartbeat(url=PING_URL, statuses=list, **kwargs)


def test_check_healthy_when_all_cameras_fresh():
    clock = Clock()
    hb = heartbeat([cam("a", 990), cam("b", 1000)], Pings(), clock)
    assert hb.check() == (True, "2 camera(s) delivering frames")


def test_check_lists_stale_and_never_seen_cameras():
    clock = Clock()
    hb = heartbeat([cam("a", 900, "stream ended"), cam("b", None), cam("c", 999)], Pings(), clock)
    healthy, message = hb.check()
    assert not healthy
    assert "a (last frame: 100s ago; stream ended)" in message
    assert "b (last frame: never; no error)" in message
    assert "c (" not in message


def test_check_without_cameras_is_unhealthy():
    assert heartbeat([], Pings(), Clock()).check() == (False, "no cameras configured")


def test_healthy_beat_pings_url():
    pings, clock = Pings(), Clock()
    statuses = [cam("a", 1000)]
    hb = heartbeat(statuses, pings, clock)
    assert hb.beat()
    (request,) = pings.requests
    assert request.method == "POST"
    assert str(request.url) == PING_URL
    assert request.content == b"1 camera(s) delivering frames"


def test_stale_camera_reports_fail_after_grace(caplog):
    pings, clock = Pings(), Clock()
    hb = heartbeat([cam("a", 900)], pings, clock)
    assert not hb.beat()  # still inside the startup grace period
    assert pings.requests == []
    after_grace(clock)
    with caplog.at_level(logging.WARNING):
        assert hb.beat()
    assert str(pings.requests[0].url) == PING_URL + "/fail"
    assert b"stale cameras: a" in pings.requests[0].content
    assert "heartbeat reported failure" in caplog.text


def test_healthy_beat_during_grace_is_sent():
    pings, clock = Pings(), Clock()
    assert heartbeat([cam("a", 1000)], pings, clock).beat()
    assert len(pings.requests) == 1


@pytest.mark.parametrize(
    ("pings", "log"),
    [
        (Pings(exc=httpx.ConnectError("cannot reach " + PING_URL)), "ping failed: ConnectError"),
        (Pings(status=503), "ping rejected: HTTP 503"),
    ],
)
def test_ping_problems_are_logged_without_url(pings, log, caplog):
    hb = heartbeat([cam("a", 1000)], pings, Clock())
    with caplog.at_level(logging.WARNING):
        assert not hb.beat()
    assert log in caplog.text
    assert "fake-uuid" not in caplog.text


def test_start_pings_and_stop_closes_owned_client():
    hb = Heartbeat(url=PING_URL, statuses=lambda: [cam("a", None)], interval_s=60)
    hb.start()
    hb.stop()
    assert not hb._thread.is_alive()
    assert hb._client.is_closed


def test_stop_keeps_injected_client_open():
    pings, clock = Pings(), Clock()
    hb = heartbeat([cam("a", 1000)], pings, clock, interval_s=60)
    hb.start()
    deadline = time.monotonic() + 5
    while not pings.requests and time.monotonic() < deadline:
        time.sleep(0.005)
    hb.stop()
    assert len(pings.requests) == 1  # one immediate beat, then waited for the interval
    assert not hb._client.is_closed


def test_stop_before_start_is_safe():
    Heartbeat(url=PING_URL, statuses=list).stop()


def test_persistently_failing_analysis_is_unhealthy():
    clock = Clock()
    error = "detector motion: RuntimeError: boom"
    hb = heartbeat(
        [cam("a", 1000, error, failing_since=939), cam("b", 1000, error, failing_since=941)],
        Pings(),
        clock,
    )
    healthy, message = hb.check()
    assert not healthy
    assert message == f"camera a: analysis failing for 61s: {error}"  # b: only 59 s so far


def test_stale_and_failing_cameras_are_both_reported():
    hb = heartbeat(
        [cam("a", 900), cam("b", 1000, "plugin x: ValueError: bad", failing_since=0)],
        Pings(),
        Clock(),
    )
    _, message = hb.check()
    assert message == (
        "stale cameras: a (last frame: 100s ago; no error); "
        "camera b: analysis failing for 1000s: plugin x: ValueError: bad"
    )


def test_failing_analysis_reports_fail_after_grace():
    pings, clock = Pings(), Clock()
    status = cam("a", 1000, "detector motion: RuntimeError: boom", failing_since=900)
    hb = heartbeat([status], pings, clock)
    assert not hb.beat()  # grace period
    after_grace(clock)
    status.last_frame_monotonic = clock.now
    assert hb.beat()
    assert str(pings.requests[0].url) == PING_URL + "/fail"
    assert b"camera a: analysis failing for 161s" in pings.requests[0].content
