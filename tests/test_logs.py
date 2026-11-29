import io
import logging

import pytest

from ipcam.logs import REDACTED, redact, setup_logging


@pytest.fixture(autouse=True)
def restore_root_logger():
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def test_redact_known_secrets_longest_first():
    assert redact("a=abcdef123 b=abcdef", ["abcdef", "abcdef123"]) == f"a={REDACTED} b={REDACTED}"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("POST https://api.telegram.org/bot123:AA-bb_cc/sendMessage", f"/bot{REDACTED}/send"),
        ("rtsp://admin:hunter2@10.0.0.5:8080/h264", f"rtsp://{REDACTED}@10.0.0.5"),
    ],
)
def test_redact_credential_patterns(text, expected):
    redacted = redact(text, [])
    assert expected in redacted
    assert "hunter2" not in redacted
    assert "AA-bb_cc" not in redacted


def test_setup_logging_redacts_messages_and_tracebacks():
    stream = io.StringIO()
    setup_logging("INFO", secrets=["supersecret", "1"], stream=stream)
    log = logging.getLogger("ipcam.test")
    log.info("token=%s flag=%s", "supersecret", "1")
    try:
        raise RuntimeError("leaked supersecret")
    except RuntimeError:
        log.exception("failed")
    output = stream.getvalue()
    assert "supersecret" not in output
    assert f"token={REDACTED} flag=1" in output  # short values are not treated as secrets
    assert f"leaked {REDACTED}" in output


def test_setup_logging_quiets_http_libraries_and_replaces_handlers():
    setup_logging("DEBUG", stream=io.StringIO())
    setup_logging("DEBUG", stream=io.StringIO())
    assert len(logging.getLogger().handlers) == 1
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
