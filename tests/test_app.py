import pytest

from ipcam.app import build_dispatcher, build_notifier
from ipcam.config import ConfigError, parse_config
from ipcam.events import Severity
from ipcam.notifiers.log import LogNotifier


def config(notifiers: dict, **extra):
    return parse_config({"version": 1, "notifiers": notifiers, **extra}, {})


def test_build_notifier():
    assert isinstance(build_notifier("n", config({"n": {"type": "log"}})), LogNotifier)


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        ({"type": "carrier-pigeon"}, "unknown notifier 'carrier-pigeon'"),
        ({"type": "log", "colour": "red"}, "invalid options for notifier 'log'"),
        ({"type": "ntfy", "topic": ""}, "ntfy topic must not be empty"),
    ],
)
def test_build_notifier_errors_name_the_entry(entry, message):
    with pytest.raises(ConfigError, match=f"notifiers.n: .*{message}"):
        build_notifier("n", config({"n": entry}))


def test_build_dispatcher_uses_enabled_routes_and_policy():
    cfg = config(
        {
            "a": {"type": "log", "min_severity": "critical"},
            "off": {"type": "log", "enabled": False},
        },
        dispatch={"retries": 5},
    )
    dispatcher = build_dispatcher(cfg)
    assert [(r.name, r.min_severity) for r in dispatcher.routes] == [("a", Severity.CRITICAL)]
    assert dispatcher._retries == 5


def test_build_dispatcher_only_selects_even_disabled():
    cfg = config({"a": {"type": "log"}, "off": {"type": "log", "enabled": False}})
    assert [r.name for r in build_dispatcher(cfg, only=["off"]).routes] == ["off"]


def test_build_dispatcher_only_rejects_unknown():
    with pytest.raises(ConfigError, match="unknown notifier"):
        build_dispatcher(config({"a": {"type": "log"}}), only=["zzz"])


def test_build_dispatcher_closes_built_notifiers_on_error(monkeypatch):
    closed: list[str] = []
    monkeypatch.setattr(LogNotifier, "close", lambda self: closed.append("log"))
    cfg = config({"good": {"type": "log"}, "bad": {"type": "nope"}})
    with pytest.raises(ConfigError):
        build_dispatcher(cfg)
    assert closed == ["log"]
