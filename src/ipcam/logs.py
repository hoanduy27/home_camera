"""Logging setup with secret redaction."""

import logging
import re
import sys
from collections.abc import Iterable
from typing import TextIO

REDACTED = "***"
MIN_SECRET_LENGTH = 6
"""Shorter environment values (``"1"``, ``"true"``) are not treated as secrets."""

# Credentials that may appear in third-party messages even if not configured
# through ${ENV}: Telegram bot tokens in API paths, and URL userinfo.
_PATTERNS = (
    re.compile(r"(?<=/bot)\d+:[A-Za-z0-9_-]+"),
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),
)

_QUIET_LOGGERS = ("httpx", "httpcore")
"""Their INFO logs print full request URLs, which can contain tokens."""


class RedactingFormatter(logging.Formatter):
    """Formatter that masks secrets in the final text, tracebacks included."""

    def __init__(self, fmt: str, secrets: Iterable[str] = ()) -> None:
        """Mask each of *secrets* that is at least ``MIN_SECRET_LENGTH`` long."""
        super().__init__(fmt)
        self._secrets = [s for s in set(secrets) if len(s) >= MIN_SECRET_LENGTH]

    def format(self, record: logging.LogRecord) -> str:
        """Format *record*, then redact."""
        return redact(super().format(record), self._secrets)


def redact(text: str, secrets: Iterable[str]) -> str:
    """Replace known *secrets* and credential-shaped substrings in *text*."""
    for secret in sorted(secrets, key=len, reverse=True):  # longest first: no partial leaks
        text = text.replace(secret, REDACTED)
    for pattern in _PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def setup_logging(
    level: str = "INFO", secrets: Iterable[str] = (), stream: TextIO | None = None
) -> None:
    """Configure the root logger to write redacted lines to *stream* (stderr)."""
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(
        RedactingFormatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s", secrets)
    )
    root = logging.getLogger()
    for old in root.handlers[:]:
        root.removeHandler(old)
    root.addHandler(handler)
    root.setLevel(level)
    for name in _QUIET_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
