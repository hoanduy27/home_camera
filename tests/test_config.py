import textwrap

import pytest

from ipcam.config import ConfigError, expand_env, load_config, parse_config
from ipcam.dispatcher import DEFAULT_COOLDOWNS
from ipcam.events import Severity


def write(tmp_path, text: str):
    path = tmp_path / "config.yaml"
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


# ---------------------------------------------------------------- env expansion


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("${A}", "alpha"),
        ("x-${A}-y", "x-alpha-y"),
        ("${MISSING:-fallback}", "fallback"),
        ("${EMPTY:-fallback}", "fallback"),
        ("${MISSING:-}", ""),
        ("${A:-unused}", "alpha"),
        ("$${A}", "${A}"),
        ("no refs $HOME", "no refs $HOME"),
    ],
)
def test_expand_env(raw, expected):
    assert expand_env(raw, {"A": "alpha", "EMPTY": ""}, set()) == expected


def test_expand_env_records_secrets_but_not_defaults():
    secrets: set[str] = set()
    expand_env("${A} ${B:-dflt}", {"A": "s3cret"}, secrets)
    assert secrets == {"s3cret"}


@pytest.mark.parametrize("env", [{}, {"A": ""}])
def test_expand_env_missing_required(env):
    with pytest.raises(ConfigError, match="environment variable A is not set"):
        expand_env("${A}", env, set())


# ---------------------------------------------------------------- parsing


def test_minimal_config_has_defaults():
    config = parse_config({"version": 1}, {})
    assert config.notifiers == {}
    assert config.dispatch.retries == 2
    assert config.dispatch.cooldowns == DEFAULT_COOLDOWNS
    assert config.logging.level == "INFO"
    assert config.secrets == frozenset()


def test_full_config(tmp_path):
    path = write(
        tmp_path,
        """
        version: 1
        notifiers:
          family-ha:
            type: homeassistant
            min_severity: warning
            url: http://ha:8123
            webhook_id: ${HA_WEBHOOK}
            include_snapshot: false
          backup:
            type: log
            enabled: false
        dispatch:
          retries: 4
          backoff_s: 0.5
          cooldown_s:
            critical: 10
        logging:
          level: debug
        """,
    )
    config = load_config(path, {"HA_WEBHOOK": "hook-123456"})
    ha = config.notifiers["family-ha"]
    assert ha.type == "homeassistant"
    assert ha.min_severity is Severity.WARNING
    assert ha.options == {
        "url": "http://ha:8123",
        "webhook_id": "hook-123456",
        "include_snapshot": False,
    }
    assert config.notifiers["backup"].enabled is False
    assert config.notifiers["backup"].options == {}
    assert config.dispatch.cooldowns[Severity.CRITICAL] == 10
    assert config.dispatch.cooldowns[Severity.INFO] == DEFAULT_COOLDOWNS[Severity.INFO]
    assert config.logging.level == "DEBUG"
    assert config.secrets == {"hook-123456"}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({}, "version: Field required"),
        ({"version": 2}, "version: Input should be 1"),
        ({"version": 1, "extra": 1}, "extra: Extra inputs are not permitted"),
        ({"version": 1, "notifiers": {"x": {}}}, "notifiers.x.type: Field required"),
        (
            {"version": 1, "notifiers": {"x": {"type": "log", "min_severity": "loud"}}},
            "notifiers.x.min_severity",
        ),
        ({"version": 1, "notifiers": {"Bad Name": {"type": "log"}}}, "notifiers.Bad Name"),
        ({"version": 1, "dispatch": {"retries": -1}}, "dispatch.retries"),
        ({"version": 1, "logging": {"level": "loud"}}, "logging.level"),
    ],
)
def test_invalid_configs(data, message):
    with pytest.raises(ConfigError, match="invalid configuration") as info:
        parse_config(data, {})
    assert message in str(info.value)


@pytest.mark.parametrize("data", [None, [], "text"])
def test_top_level_must_be_mapping(data):
    with pytest.raises(ConfigError, match="must be a YAML mapping"):
        parse_config(data, {})


def test_env_expansion_inside_lists():
    config = parse_config(
        {"version": 1, "notifiers": {"x": {"type": "log", "tags": ["${T}", 3]}}}, {"T": "tagval"}
    )
    assert config.notifiers["x"].options == {"tags": ["tagval", 3]}


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="cannot read config"):
        load_config(tmp_path / "nope.yaml", {})


def test_invalid_yaml(tmp_path):
    with pytest.raises(ConfigError, match="invalid YAML"):
        load_config(write(tmp_path, "version: [1\n"), {})
