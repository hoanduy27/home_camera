import base64
import json
import logging
import re
from collections.abc import Callable

import httpx
import pytest

from conftest import make_event
from ipcam import testing
from ipcam.events import Severity
from ipcam.notifiers import NotificationError, notifiers
from ipcam.notifiers.homeassistant import HomeAssistantNotifier
from ipcam.notifiers.log import LogNotifier
from ipcam.notifiers.ntfy import NtfyNotifier, _header_value
from ipcam.notifiers.telegram import TelegramNotifier

FAKE_TOKEN = "123456:FAKE-test-token"  # not a real credential
JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


class Recorder:
    """httpx MockTransport handler that records requests and returns a canned response."""

    def __init__(self, status: int = 200) -> None:
        self.status = status
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json={"ok": self.status < 400})

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1]

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))


def raising_client(exc: Exception) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exc

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_builtin_notifiers_registered():
    assert notifiers.names() == ["homeassistant", "log", "ntfy", "telegram"]


# ---------------------------------------------------------------- log


def test_log_notifier_uses_severity_level(caplog):
    with caplog.at_level(logging.INFO, logger="ipcam.alerts"):
        LogNotifier().send(make_event(severity=Severity.WARNING))
    (record,) = caplog.records
    assert record.levelno == logging.WARNING
    assert "fall.confirmed" in record.getMessage()


# ---------------------------------------------------------------- ntfy


def test_ntfy_json_publish_without_snapshot():
    rec = Recorder()
    NtfyNotifier(topic="family", server="https://ntfy.example/", client=rec.client()).send(
        make_event(message="Living room")
    )
    req = rec.last
    assert (req.method, str(req.url)) == ("POST", "https://ntfy.example")
    body = json.loads(req.content)
    assert body == {
        "topic": "family",
        "title": "Fall detected",
        "message": "Living room",
        "priority": 5,
        "tags": ["rotating_light", "fall.confirmed"],
    }
    assert "authorization" not in req.headers


def test_ntfy_token_and_click():
    rec = Recorder()
    NtfyNotifier(topic="t", token="tk", click="https://ha.example", client=rec.client()).send(
        make_event(severity=Severity.INFO)
    )
    assert rec.last.headers["authorization"] == "Bearer tk"
    body = json.loads(rec.last.content)
    assert body["click"] == "https://ha.example"
    assert body["priority"] == 3
    assert body["message"] == "Fall detected"


def test_ntfy_snapshot_upload_with_utf8_headers():
    rec = Recorder()
    NtfyNotifier(topic="t", click="https://ha.example", client=rec.client()).send(
        make_event(title="Phát hiện té ngã", snapshot=JPEG, severity=Severity.WARNING)
    )
    req = rec.last
    assert (req.method, str(req.url)) == ("PUT", "https://ntfy.sh/t")
    assert req.content == JPEG
    assert req.headers["filename"] == "snapshot.jpg"
    assert req.headers["priority"] == "4"
    assert req.headers["tags"] == "warning,fall.confirmed"
    assert req.headers["click"] == "https://ha.example"
    title = req.headers["title"]
    assert title.startswith("=?UTF-8?B?")
    assert base64.b64decode(title[10:-2]).decode() == "Phát hiện té ngã"


@pytest.mark.parametrize(
    ("text", "encoded"),
    [("plain", "plain"), ("two\nlines", "=?UTF-8?B?dHdvCmxpbmVz?=")],
)
def test_ntfy_header_value(text, encoded):
    assert _header_value(text) == encoded


def test_ntfy_rejects_empty_topic():
    with pytest.raises(ValueError, match="topic"):
        NtfyNotifier(topic="")


# ---------------------------------------------------------------- Home Assistant


def test_homeassistant_posts_event_json_with_snapshot():
    rec = Recorder()
    HomeAssistantNotifier(url="http://ha:8123/", webhook_id="hook", client=rec.client()).send(
        make_event(snapshot=JPEG)
    )
    req = rec.last
    assert str(req.url) == "http://ha:8123/api/webhook/hook"
    body = json.loads(req.content)
    assert body["schema"] == "ipcam.event/v1"
    assert body["has_snapshot"] is True
    assert base64.b64decode(body["snapshot_jpeg_b64"]) == JPEG


def test_homeassistant_can_omit_snapshot():
    rec = Recorder()
    HomeAssistantNotifier(
        url="http://ha", webhook_id="h", include_snapshot=False, client=rec.client()
    ).send(make_event(snapshot=JPEG))
    assert "snapshot_jpeg_b64" not in json.loads(rec.last.content)


@pytest.mark.parametrize("kwargs", [{"url": "", "webhook_id": "h"}, {"url": "x", "webhook_id": ""}])
def test_homeassistant_requires_url_and_id(kwargs):
    with pytest.raises(ValueError, match="must not be empty"):
        HomeAssistantNotifier(**kwargs)


# ---------------------------------------------------------------- Telegram


def test_telegram_send_message():
    rec = Recorder()
    TelegramNotifier(bot_token=FAKE_TOKEN, chat_id=-100, client=rec.client()).send(
        make_event(severity=Severity.INFO, message="hello")
    )
    req = rec.last
    assert str(req.url) == f"https://api.telegram.org/bot{FAKE_TOKEN}/sendMessage"
    body = json.loads(req.content)
    assert body == {
        "chat_id": "-100",
        "text": "\N{INFORMATION SOURCE} Fall detected\nhello",
        "disable_notification": True,
    }


def test_telegram_send_photo_with_truncated_caption():
    rec = Recorder()
    TelegramNotifier(bot_token=FAKE_TOKEN, chat_id="42", client=rec.client()).send(
        make_event(message="x" * 2000, snapshot=JPEG)
    )
    req = rec.last
    assert str(req.url).endswith("/sendPhoto")
    content = req.content
    assert JPEG in content
    assert b'name="disable_notification"\r\n\r\nfalse' in content
    caption = content.split(b'name="caption"\r\n\r\n')[1].split(b"\r\n--")[0].decode()
    assert len(caption) == 1024
    assert caption.endswith("\N{HORIZONTAL ELLIPSIS}")


def test_telegram_short_text_not_truncated():
    rec = Recorder()
    TelegramNotifier(bot_token=FAKE_TOKEN, chat_id="1", client=rec.client()).send(make_event())
    assert json.loads(rec.last.content)["text"] == "\N{POLICE CARS REVOLVING LIGHT} Fall detected"


def test_telegram_requires_token_and_chat():
    with pytest.raises(ValueError, match="must not be empty"):
        TelegramNotifier(bot_token="", chat_id="1")


# ---------------------------------------------------------------- HTTP errors

HTTP_NOTIFIERS: list[Callable[[httpx.Client], object]] = [
    lambda c: NtfyNotifier(topic="t", client=c),
    lambda c: HomeAssistantNotifier(url="http://ha", webhook_id="h", client=c),
    lambda c: TelegramNotifier(bot_token=FAKE_TOKEN, chat_id="1", client=c),
]


@pytest.mark.parametrize("factory", HTTP_NOTIFIERS)
@pytest.mark.parametrize(
    ("status", "is_retryable"), [(500, True), (503, True), (429, True), (400, False), (404, False)]
)
def test_http_status_errors(factory, status, is_retryable):
    notifier = factory(Recorder(status).client())
    with pytest.raises(NotificationError, match=f"HTTP {status}") as info:
        notifier.send(make_event())
    assert info.value.retryable is is_retryable
    assert FAKE_TOKEN not in str(info.value)


@pytest.mark.parametrize("factory", HTTP_NOTIFIERS)
@pytest.mark.parametrize(
    ("exc", "message"),
    [
        (httpx.ConnectTimeout("t"), "timed out"),
        (httpx.ConnectError(f"cannot reach /bot{FAKE_TOKEN}"), "network error (ConnectError)"),
    ],
)
def test_http_transport_errors_are_retryable_and_secret_free(factory, exc, message):
    notifier = factory(raising_client(exc))
    with pytest.raises(NotificationError, match=re.escape(message)) as info:
        notifier.send(make_event())
    assert info.value.retryable
    assert info.value.__suppress_context__
    assert FAKE_TOKEN not in str(info.value)


def test_injected_client_is_not_closed():
    client = Recorder().client()
    NtfyNotifier(topic="t", client=client).close()
    assert not client.is_closed


def test_owned_client_is_closed():
    notifier = NtfyNotifier(topic="t")
    notifier.close()
    assert notifier._client.is_closed


def test_base_close_is_a_no_op():
    LogNotifier().close()


# ---------------------------------------------------------------- contracts


def ok_client() -> httpx.Client:
    return Recorder().client()


class TestLogContract(testing.NotifierContract):
    component = LogNotifier
    name = "log"


class TestNtfyContract(testing.NotifierContract):
    component = NtfyNotifier
    name = "ntfy"
    invalid_options = ({"topic": ""},)

    def options(self):
        return {"topic": "fake-secret-topic", "token": "fake-ntfy-token", "client": ok_client()}

    def failing(self):
        return NtfyNotifier(topic="fake-secret-topic", client=Recorder(500).client())


class TestHomeAssistantContract(testing.NotifierContract):
    component = HomeAssistantNotifier
    name = "homeassistant"
    invalid_options = ({"url": ""}, {"webhook_id": ""})

    def options(self):
        return {"url": "http://ha.test", "webhook_id": "fake-webhook-id", "client": ok_client()}

    def failing(self):
        return HomeAssistantNotifier(
            url="http://ha.test", webhook_id="fake-webhook-id", client=Recorder(404).client()
        )


class TestTelegramContract(testing.NotifierContract):
    component = TelegramNotifier
    name = "telegram"
    invalid_options = ({"bot_token": ""},)

    def options(self):
        return {"bot_token": "fake-bot-token", "chat_id": "42", "client": ok_client()}

    def failing(self):
        return TelegramNotifier(
            bot_token="fake-bot-token",
            chat_id="42",
            client=raising_client(
                httpx.ConnectError("cannot reach https://api.telegram.org/botfake-bot-token")
            ),
        )
