import time

import pytest
from fastapi.testclient import TestClient

from conftest import make_frame
from ipcam.api import create_app
from ipcam.config import parse_config
from ipcam.runtime import Runtime

TOKEN = "test-token-0123456789"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
SNAPSHOT = b"\xff\xd8fake-test-jpeg"


def runtime(**api) -> Runtime:
    return Runtime(
        parse_config(
            {
                "version": 1,
                "notifiers": {
                    "log": {"type": "log"},
                    "quiet": {"type": "log", "min_severity": "critical"},
                },
                "cameras": {
                    "livingroom": {
                        "name": "Living room",
                        "source": {"url": "x"},
                        "detectors": {"motion": {}},
                        "plugins": {"inactivity": {}},
                    }
                },
                "api": {"token": TOKEN, **api},
            },
            {},
        )
    )


@pytest.fixture
def rt():
    r = runtime()
    yield r
    r.stop()


@pytest.fixture
def client(rt):
    with TestClient(create_app(rt, test_snapshot=SNAPSHOT)) as c:
        yield c


# ---------------------------------------------------------------- auth


@pytest.mark.parametrize(
    "path", ["/cameras", "/cameras/livingroom/snapshot", "/events", "/plugins"]
)
def test_protected_endpoints_need_the_token(client, path):
    missing = client.get(path)
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"
    assert client.get(path, headers={"Authorization": "Bearer wrong-token"}).status_code == 401


def test_notify_requires_token(client):
    assert client.post("/notify/test").status_code == 401


def test_without_configured_token_everything_protected_is_refused():
    rt = Runtime(parse_config({"version": 1, "api": {"enabled": False}}, {}))
    with TestClient(create_app(rt)) as c:
        assert (
            c.get("/plugins", headers={"Authorization": "Bearer anything-at-all"}).status_code
            == 401
        )
        assert c.get("/health").status_code == 200


# ---------------------------------------------------------------- health / cameras


def test_health_is_public_and_reports_degraded_until_connected(client, rt):
    body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert body["cameras"] == {
        "livingroom": {"connected": False, "frame_age_s": None, "analysis_failing_s": None}
    }
    rt.workers["livingroom"].status.connected = True
    rt.workers["livingroom"].analyze(make_frame(moving=None))
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["cameras"]["livingroom"]["frame_age_s"] < 5


def test_cameras(client, rt, monkeypatch):
    monkeypatch.setattr(rt, "gateway_ready", lambda camera: camera == "livingroom")
    rt.workers["livingroom"].analyze(make_frame(moving=None))
    (cam,) = client.get("/cameras", headers=AUTH).json()
    assert cam["id"] == "livingroom"
    assert cam["name"] == "Living room"
    assert cam["gateway_ready"] is True
    assert cam["frames_analyzed"] == 1
    assert cam["plugins"] == ["inactivity"]
    assert list(cam["detectors"]) == ["motion"]
    assert cam["detectors"]["motion"]["last_moving"] is None
    assert "last_motion_time" not in cam
    assert cam["last_error"] is None


def test_snapshot(client, rt):
    assert client.get("/cameras/nope/snapshot", headers=AUTH).status_code == 404
    no_frame = client.get("/cameras/livingroom/snapshot", headers=AUTH)
    assert no_frame.status_code == 503
    assert no_frame.json() == {"detail": "no frame received yet"}
    rt.workers["livingroom"].analyze(make_frame(moving=None))
    response = client.get("/cameras/livingroom/snapshot", headers=AUTH)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith(b"\xff\xd8")


# ---------------------------------------------------------------- notify / events


def test_notify_test_defaults(client):
    body = client.post("/notify/test", headers=AUTH).json()
    assert body == {"delivered": ["log", "quiet"], "skipped": [], "failed": {}}


def test_notify_test_options_and_events(client):
    body = client.post(
        "/notify/test",
        headers=AUTH,
        json={"severity": "info", "notifiers": ["log", "quiet"], "snapshot": False},
    ).json()
    assert body == {"delivered": ["log"], "skipped": ["quiet"], "failed": {}}
    (event,) = client.get("/events", headers=AUTH).json()
    assert event["type"] == "test.notification"
    assert event["severity"] == "info"
    assert event["has_snapshot"] is False
    assert event["delivered"] == ["log"]
    assert event["schema"] == "ipcam.event/v1"


def test_notify_test_attaches_snapshot(client, rt):
    client.post("/notify/test", headers=AUTH)
    assert rt.events.recent(1)[0].event.snapshot == SNAPSHOT


def test_notify_test_rejects_unknown_notifier_and_severity(client):
    unknown = client.post("/notify/test", headers=AUTH, json={"notifiers": ["nope"]})
    assert unknown.status_code == 400
    assert "unknown notifier(s): nope" in unknown.json()["detail"]
    assert client.post("/notify/test", headers=AUTH, json={"severity": "loud"}).status_code == 422


def test_events_limit_and_camera_filter(client, rt):
    for _ in range(3):
        client.post("/notify/test", headers=AUTH, json={"snapshot": False})
    assert len(client.get("/events?limit=2", headers=AUTH).json()) == 2
    assert client.get("/events?camera=test", headers=AUTH).json()
    assert client.get("/events?camera=livingroom", headers=AUTH).json() == []
    assert client.get("/events?limit=0", headers=AUTH).status_code == 422


# ---------------------------------------------------------------- system / docs


def test_plugins_lists_every_registry(client):
    body = client.get("/plugins", headers=AUTH).json()
    assert {"first_activity", "inactivity"} <= set(body["plugins"])
    assert "motion" in body["detectors"]
    assert {"mediamtx", "static"} <= set(body["gateways"])
    assert "opencv" in body["sources"]
    assert "ntfy" in body["notifiers"]


def test_swagger_and_openapi(client):
    assert client.get("/docs").status_code == 200
    spec = client.get("/openapi.json").json()
    assert spec["info"]["title"] == "ipcam"
    assert set(spec["paths"]) == {
        "/health",
        "/cameras",
        "/cameras/{camera_id}/snapshot",
        "/events",
        "/notify/test",
        "/plugins",
    }
    assert "HTTPBearer" in spec["components"]["securitySchemes"]
    assert "security" not in spec["paths"]["/health"]["get"]
    assert spec["paths"]["/cameras"]["get"]["security"] == [{"HTTPBearer": []}]
    assert "401" in spec["paths"]["/cameras"]["get"]["responses"]
    assert (
        "image/jpeg"
        in spec["paths"]["/cameras/{camera_id}/snapshot"]["get"]["responses"]["200"]["content"]
    )


def test_health_is_degraded_while_analysis_keeps_failing(client, rt):
    status = rt.workers["livingroom"].status
    status.connected = True
    rt.workers["livingroom"].analyze(make_frame(moving=None))
    limit = rt.config.heartbeat.max_frame_age_s
    status.failing_since_monotonic = time.monotonic() - limit / 2
    assert client.get("/health").json()["status"] == "ok"  # failing, but not for long
    status.failing_since_monotonic = time.monotonic() - limit - 1
    body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert body["cameras"]["livingroom"]["analysis_failing_s"] > limit
