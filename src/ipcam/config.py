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

import yaml
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    PrivateAttr,
    ValidationError,
)

from ipcam.dispatcher import DEFAULT_COOLDOWNS
from ipcam.events import Severity

_ENV_REF = re.compile(r"\$\$\{|\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
_NAME = r"^[a-z0-9][a-z0-9_-]*$"


class ConfigError(ValueError):
    """The configuration file is missing, malformed or invalid."""


def expand_env(value: str, env: Mapping[str, str], secrets: set[str]) -> str:
    """Expand ``${...}`` references in *value*, adding used values to *secrets*."""

    def replace(match: re.Match[str]) -> str:
        if match.group(0) == "$${":
            return "${"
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


class Config(_Strict):
    """Top-level configuration (schema version 1)."""

    version: Literal[1]
    notifiers: dict[Annotated[str, Field(pattern=_NAME)], NotifierConfig] = Field(
        default_factory=dict
    )
    dispatch: DispatchConfig = Field(default_factory=DispatchConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)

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
