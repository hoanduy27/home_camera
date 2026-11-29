"""Build runtime objects from a validated :class:`~ipcam.config.Config`."""

from collections.abc import Collection

from ipcam.config import Config, ConfigError
from ipcam.dispatcher import Dispatcher, Route
from ipcam.notifiers import Notifier, notifiers
from ipcam.registry import RegistryError


def build_notifier(name: str, config: Config) -> Notifier:
    """Instantiate the notifier configured as *name*."""
    entry = config.notifiers[name]
    try:
        return notifiers.create(entry.type, **entry.options)
    except (RegistryError, TypeError, ValueError) as exc:
        msg = f"notifiers.{name}: {exc}"
        raise ConfigError(msg) from None


def build_dispatcher(config: Config, *, only: Collection[str] | None = None) -> Dispatcher:
    """Create a dispatcher for enabled notifiers (or just those named in *only*)."""
    if only is not None:
        unknown = sorted(set(only) - config.notifiers.keys())
        if unknown:
            msg = f"unknown notifier(s): {', '.join(unknown)}"
            raise ConfigError(msg)
    routes = []
    try:
        for name, entry in config.notifiers.items():
            selected = name in only if only is not None else entry.enabled
            if selected:
                routes.append(Route(name, build_notifier(name, config), entry.min_severity))
    except ConfigError:
        for route in routes:
            route.notifier.close()
        raise
    return Dispatcher(
        routes,
        retries=config.dispatch.retries,
        backoff_s=config.dispatch.backoff_s,
        cooldowns=config.dispatch.cooldowns,
    )
