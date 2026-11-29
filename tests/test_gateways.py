import base64

import httpx
import pytest

from ipcam import testing
from ipcam.gateways import gateways, with_credentials
from ipcam.gateways.mediamtx import MediaMTXGateway
from ipcam.gateways.static import StaticGateway

READ_PASS = "p@ss:w/rd#1"  # fake; contains characters that must be URL-encoded


def test_builtin_gateways_registered():
    assert {"mediamtx", "static"} <= set(gateways.names())


# ---------------------------------------------------------------- with_credentials


@pytest.mark.parametrize(
    ("username", "password", "expected"),
    [
        (None, None, "rtsp://host:8554/cam"),
        ("", "x", "rtsp://host:8554/cam"),
        ("reader", None, "rtsp://reader@host:8554/cam"),
        ("reader", READ_PASS, "rtsp://reader:p%40ss%3Aw%2Frd%231@host:8554/cam"),
        ("a b", "c", "rtsp://a%20b:c@host:8554/cam"),
    ],
)
def test_with_credentials(username, password, expected):
    assert with_credentials("rtsp://host:8554/cam", username, password) == expected


def test_with_credentials_replaces_existing_userinfo():
    assert with_credentials("rtsp://old:creds@host/cam", "new", "pw") == "rtsp://new:pw@host/cam"


# ---------------------------------------------------------------- mediamtx


class Api:
    def __init__(self, status: int = 200, body: object = None, exc: Exception | None = None):
        self.status, self.body, self.exc = status, body, exc
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.exc:
            raise self.exc
        return httpx.Response(self.status, json=self.body)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def gateway(api: Api, **kwargs) -> MediaMTXGateway:
    return MediaMTXGateway(
        url="rtsp://mediamtx:8554/",
        api="http://mediamtx:9997/",
        username="reader",
        password=READ_PASS,
        client=api.client(),
        **kwargs,
    )


def test_mediamtx_stream_url_embeds_encoded_read_login():
    gw = gateway(Api())
    assert gw.stream_url("livingroom") == (
        "rtsp://reader:p%40ss%3Aw%2Frd%231@mediamtx:8554/livingroom"
    )


def test_mediamtx_stream_url_without_login():
    assert MediaMTXGateway(username=None).stream_url("cam") == "rtsp://mediamtx:8554/cam"


@pytest.mark.parametrize(
    ("body", "ready"),
    [
        ({"available": True, "online": True}, True),
        ({"available": False, "online": True}, False),  # online is true even when unreachable
        ({"ready": True}, True),  # older MediaMTX without `available`
        ({}, False),
    ],
)
def test_mediamtx_is_ready_reads_available(body, ready):
    api = Api(body=body)
    assert gateway(api).is_ready("livingroom") is ready
    request = api.requests[0]
    assert str(request.url) == "http://mediamtx:9997/v3/paths/get/livingroom"
    expected = base64.b64encode(f"reader:{READ_PASS}".encode()).decode()
    assert request.headers["authorization"] == f"Basic {expected}"


def test_mediamtx_unknown_path_is_not_ready():
    assert gateway(Api(status=404, body={"error": "path not found"})).is_ready("x") is False


@pytest.mark.parametrize(
    "api", [Api(status=500, body={}), Api(status=401, body={}), Api(exc=httpx.ConnectError("no"))]
)
def test_mediamtx_api_problems_mean_unknown(api):
    assert gateway(api).is_ready("livingroom") is None


def test_mediamtx_without_api_is_unknown():
    assert MediaMTXGateway(api=None).is_ready("cam") is None


def test_mediamtx_without_login_sends_no_auth():
    api = Api(body={"available": True})
    MediaMTXGateway(api="http://m:9997", client=api.client()).is_ready("cam")
    assert "authorization" not in api.requests[0].headers


def test_mediamtx_closes_only_owned_client():
    injected = Api().client()
    gateway(Api()).close()
    MediaMTXGateway(client=injected).close()
    assert not injected.is_closed
    owned = MediaMTXGateway()
    owned.close()
    assert owned._client.is_closed


# ---------------------------------------------------------------- static


def test_static_gateway():
    gw = StaticGateway(urls={"cam": "rtsp://direct/stream", "file": "/videos/a.mp4"})
    assert gw.stream_url("cam") == "rtsp://direct/stream"
    assert gw.stream_url("file") == "/videos/a.mp4"
    assert gw.is_ready("cam") is None
    gw.close()  # base no-op


def test_static_gateway_unknown_camera():
    with pytest.raises(ValueError, match="no URL configured for camera 'x'"):
        StaticGateway(urls={}).stream_url("x")


# ---------------------------------------------------------------- contracts


class TestMediaMTXContract(testing.GatewayContract):
    component = MediaMTXGateway
    name = "mediamtx"

    def options(self):
        return {
            "username": "reader",
            "password": READ_PASS,
            "client": Api(body={"available": True}).client(),
        }

    def test_stream_url_encodes_the_read_login(self):
        assert "p%40ss%3Aw%2Frd%231@" in self.create().stream_url(testing.CAMERA)


class TestStaticContract(testing.GatewayContract):
    component = StaticGateway
    name = "static"

    def options(self):
        return {"urls": {testing.CAMERA: "rtsp://cam-1/stream", testing.OTHER_CAMERA: "clip.mp4"}}
