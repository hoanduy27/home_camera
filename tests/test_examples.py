"""The shipped example files must stay valid and consistent with each other."""

import re
from pathlib import Path

from ipcam.app import build_dispatcher
from ipcam.config import load_config

ROOT = Path(__file__).resolve().parents[1]


def parse_env_example() -> dict[str, str]:
    env = {}
    for line in (ROOT / ".env.example").read_text().splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            env[key] = value
    return env


def test_example_config_validates_with_example_env():
    config = load_config(ROOT / "config.example.yaml", parse_env_example())
    dispatcher = build_dispatcher(config)
    dispatcher.close()
    assert [r.name for r in dispatcher.routes] == ["log", "family-ha", "ntfy"]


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
