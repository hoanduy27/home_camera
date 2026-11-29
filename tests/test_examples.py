"""The shipped example files must stay valid and consistent with each other."""

import re
from pathlib import Path

import pytest

from ipcam.config import ConfigError, load_config
from ipcam.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]


def parse_env_example() -> dict[str, str]:
    env = {}
    for line in (ROOT / ".env.example").read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            env[key] = value
    return env


FILLED = "example-value-0123456789"  # stands in for a secret the user fills in


def filled_env() -> dict[str, str]:
    """The example env as a user would complete it: every blank value filled."""
    return {key: value or FILLED for key, value in parse_env_example().items()}


def test_example_config_is_valid_once_env_is_filled_in():
    runtime = Runtime(load_config(ROOT / "config.example.yaml", filled_env()))
    try:
        assert [r.name for r in runtime.dispatcher.routes] == ["log", "family-ha", "ntfy"]
        assert list(runtime.workers) == ["livingroom"]
        assert runtime.workers["livingroom"].status.plugins == ["first_activity", "inactivity"]
        assert runtime.config.api.enabled
        assert runtime.heartbeat is not None
    finally:
        runtime.stop()


def test_unfilled_secrets_are_refused():
    with pytest.raises(ConfigError, match="is not set"):
        load_config(ROOT / "config.example.yaml", parse_env_example())


def test_every_required_variable_is_documented():
    lines = (ROOT / "config.example.yaml").read_text().splitlines()
    text = "\n".join(line for line in lines if not line.lstrip().startswith("#"))
    required = set(re.findall(r"\$\{([A-Z0-9_]+)\}", text))
    documented = set(
        re.findall(r"^#? ?([A-Z0-9_]+)=", (ROOT / ".env.example").read_text(), re.MULTILINE)
    )
    assert required <= documented


def test_env_example_has_camera_credentials():
    env = parse_env_example()
    assert {"CAM_LIVING_ROOM_USERNAME", "CAM_LIVING_ROOM_PASSWORD"} <= env.keys()
