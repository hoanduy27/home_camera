"""Load and validate the YAML configuration.

String values may reference the environment:

- ``${NAME}`` — required; loading fails if ``NAME`` is unset or empty.
- ``${NAME:-default}`` — ``default`` when ``NAME`` is unset or empty.
- ``$${`` — a literal ``${``.

Values substituted from the environment are remembered as secrets so logs
can redact them.
"""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PositiveFloat,
    PositiveInt,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from ipcam.dispatcher import DEFAULT_COOLDOWNS
from ipcam.events import Severity

_ENV_REF = re.compile(r"\$\$\{|\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_NAME = r"^[a-z0-9][a-z0-9_-]*$"
_CAMERA_ID = r"^[a-z0-9][a-z0-9-]*$"
"""Camera ids double as gateway path names: no underscores (see deploy docs)."""
_ESCAPED_REF = "$${"
"""Written in config to mean a literal ``${``."""
_LITERAL_REF = "${"
MAX_PORT = 65535
MIN_TOKEN_LENGTH = 16
"""Shorter API tokens are rejected as guessable."""


class ConfigError(ValueError):
    """The configuration file is missing, malformed or invalid."""


def expand_env(value: str, env: Mapping[str, str], secrets: set[str]) -> str:
    """Expand ``${...}`` references in *value*, adding used values to *secrets*."""

    def replace(match: re.Match[str]) -> str:
        if match.group(0) == _ESCAPED_REF:
            return _LITERAL_REF
        name, default = match.group(1), match.group(2)
        found = env.get(name, "")
        if found:
            secrets.add(found)
            return found
        if default is not None:
            return default
        msg = f"environment variable {name} is not set"
        raise ConfigError(msg)

    return _ENV_REF.sub(replace, value)


def _expand_tree(node: object, env: Mapping[str, str], secrets: set[str]) -> object:
    if isinstance(node, str):
        return expand_env(node, env, secrets)
    if isinstance(node, dict):
        return {k: _expand_tree(v, env, secrets) for k, v in node.items()}
    if isinstance(node, list):
        return [_expand_tree(v, env, secrets) for v in node]
    return node


SeverityField = Annotated[Severity, BeforeValidator(Severity.parse)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class NotifierConfig(BaseModel):
    """One notifier route. Keys other than the ones below are notifier options."""

    model_config = ConfigDict(extra="allow", frozen=True)

    type: str
    min_severity: SeverityField = Severity.INFO
    enabled: bool = True

    @property
    def options(self) -> dict[str, Any]:
        """Notifier-specific options passed to its constructor."""
        return dict(self.model_extra or {})


class DispatchConfig(_Strict):
    """Retry and cooldown policy."""

    retries: NonNegativeInt = 2
    backoff_s: NonNegativeFloat = 2.0
    cooldown_s: dict[SeverityField, NonNegativeFloat] = Field(default_factory=dict)

    @property
    def cooldowns(self) -> dict[Severity, float]:
        """Cooldowns with defaults filled in for unspecified severities."""
        return {**DEFAULT_COOLDOWNS, **self.cooldown_s}


class LoggingConfig(_Strict):
    """Logging options."""

    level: Annotated[
        Literal["DEBUG", "INFO", "WARNING", "ERROR"],
        BeforeValidator(lambda v: v.upper() if isinstance(v, str) else v),
    ] = "INFO"


class _Component(BaseModel):
    """A registry component: ``type`` plus free-form options passed to its constructor."""

    model_config = ConfigDict(extra="allow", frozen=True)

    @property
    def options(self) -> dict[str, Any]:
        """Component-specific options."""
        return dict(self.model_extra or {})


class GatewayConfig(_Component):
    """Media gateway (``mediamtx``, ``static``, ...); other keys are its options."""

    type: str = "mediamtx"


class SourceConfig(_Component):
    """Frame source; other keys are its options.

    ``url`` overrides the gateway (direct camera access or a video file).
    """

    type: str = "opencv"
    url: str | None = None


class InstanceConfig(_Component):
    """One detector or plugin instance; other keys are its options.

    ``type`` defaults to the instance name (the key in the mapping).
    """

    type: str | None = None
    enabled: bool = True


class DetectorConfig(InstanceConfig):
    """One detector instance (``motion``, ...); validated by the detector itself."""


class PluginConfig(InstanceConfig):
    """One plugin instance (``inactivity``, ...); validated by the plugin itself."""


_MOTION_MIGRATION = (
    "the camera-level `motion:` key was replaced by the `motion` detector (D-015); "
    "move its options under `detectors:`, e.g. "
    "`detectors: {motion: {threshold: 25, min_area: 0.002}}`"
)
_OLD_MOTION_KEY = "motion"
"""Camera-level key removed in M2.5; rejected with :data:`_MOTION_MIGRATION`."""


class CameraConfig(_Strict):
    """One camera: where frames come from, its detectors and its plugins."""

    name: str | None = None
    enabled: bool = True
    analysis_fps: PositiveFloat = 2.0
    source: SourceConfig = Field(default_factory=SourceConfig)
    detectors: dict[Annotated[str, Field(pattern=_NAME)], DetectorConfig] = Field(
        default_factory=dict
    )
    plugins: dict[Annotated[str, Field(pattern=_NAME)], PluginConfig] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _no_old_motion_key(cls, data: object) -> object:
        if isinstance(data, dict) and _OLD_MOTION_KEY in data:
            raise ValueError(_MOTION_MIGRATION)
        return data


class HeartbeatConfig(_Strict):
    """Dead-man's switch; disabled when ``url`` is empty."""

    url: str | None = None
    interval_s: PositiveFloat = 60.0
    max_frame_age_s: PositiveFloat = 120.0

    @field_validator("url")
    @classmethod
    def _empty_is_none(cls, v: str | None) -> str | None:
        return v or None


class ApiConfig(_Strict):
    """REST API (FastAPI, Swagger UI at ``/docs``)."""

    enabled: bool = True
    host: str = "0.0.0.0"  # noqa: S104 - runs in a container; exposure is decided by compose
    port: Annotated[int, Field(ge=1, le=MAX_PORT)] = 8001
    token: Annotated[str, Field(min_length=MIN_TOKEN_LENGTH)] | None = None
    recent_events: PositiveInt = 200

    @model_validator(mode="after")
    def _token_required(self) -> "ApiConfig":
        if self.enabled and self.token is None:
            msg = (
                "api.token is required when the API is enabled "
                f"(min. {MIN_TOKEN_LENGTH} characters)"
            )
            raise ValueError(msg)
        return self


def _timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        msg = f"unknown timezone {value!r} (use an IANA name such as 'Europe/Berlin')"
        raise ValueError(msg) from None
    return value


class Config(_Strict):
    """Top-level configuration (schema version 1)."""

    version: Literal[1]
    timezone: Annotated[str, AfterValidator(_timezone)] = "UTC"
    notifiers: dict[Annotated[str, Field(pattern=_NAME)], NotifierConfig] = Field(
        default_factory=dict
    )
    dispatch: DispatchConfig = Field(default_factory=DispatchConfig)
    gateway: GatewayConfig | None = None
    cameras: dict[Annotated[str, Field(pattern=_CAMERA_ID)], CameraConfig] = Field(
        default_factory=dict
    )
    heartbeat: HeartbeatConfig = Field(default_factory=HeartbeatConfig)
    api: ApiConfig = Field(default_factory=lambda: ApiConfig(enabled=False))
    logging: LoggingConfig = Field(default_factory=LoggingConfig)

    @model_validator(mode="after")
    def _cameras_have_a_source(self) -> "Config":
        for cam_id, cam in self.cameras.items():
            if cam.enabled and cam.source.url is None and self.gateway is None:
                msg = f"camera {cam_id!r} needs source.url or a top-level gateway"
                raise ValueError(msg)
        return self

    @property
    def tz(self) -> ZoneInfo:
        """The household timezone."""
        return ZoneInfo(self.timezone)

    _secrets: frozenset[str] = PrivateAttr(default=frozenset())

    @property
    def secrets(self) -> frozenset[str]:
        """Values taken from the environment; redact these from logs."""
        return self._secrets


def _format_errors(exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        where = ".".join(str(p) for p in err["loc"]) or "<root>"
        lines.append(f"  {where}: {err['msg']}")
    return "invalid configuration:\n" + "\n".join(lines)


def parse_config(data: object, env: Mapping[str, str]) -> Config:
    """Validate already-parsed YAML *data*, expanding ``${...}`` from *env*."""
    if not isinstance(data, dict):
        msg = "configuration must be a YAML mapping"
        raise ConfigError(msg)
    secrets: set[str] = set()
    expanded = _expand_tree(data, env, secrets)
    try:
        config = Config.model_validate(expanded)
    except ValidationError as exc:
        raise ConfigError(_format_errors(exc)) from None
    config._secrets = frozenset(secrets)  # noqa: SLF001 - set once, right after validation
    return config


def load_config(path: Path, env: Mapping[str, str]) -> Config:
    """Read, expand and validate the YAML file at *path*."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        msg = f"cannot read config {path}: {exc.strerror}"
        raise ConfigError(msg) from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        msg = f"invalid YAML in {path}: {exc}"
        raise ConfigError(msg) from None
    return parse_config(data, env)
