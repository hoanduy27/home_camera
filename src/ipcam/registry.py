"""Named registries with decorator registration and lazy entry-point plugins.

Every swappable component kind (notifiers, plugins, sources, ...) has one
:class:`Registry`. Built-ins register with a decorator::

    notifiers = Registry[Notifier]("notifier", group="ipcam.notifiers")


    @notifiers.register("log")
    class LogNotifier(Notifier): ...

Third-party packages expose more through the registry's entry-point group;
those are imported only when first requested, so a heavy optional plugin
costs nothing unless it is configured.
"""

import importlib
import inspect
import logging
from collections.abc import Callable, Iterable
from importlib.metadata import EntryPoint, entry_points
from typing import Any

logger = logging.getLogger(__name__)

type Factory[T] = Callable[..., T]


class RegistryError(LookupError):
    """Unknown name, duplicate registration, failed import or bad options."""


class Registry[T]:
    """A name → factory mapping for one kind of component."""

    def __init__(
        self,
        kind: str,
        *,
        group: str | None = None,
        builtins: Iterable[str] = (),
    ) -> None:
        """Create a registry.

        Args:
            kind: Human-readable component kind, used in error messages.
            group: Entry-point group searched for third-party factories.
            builtins: Modules imported on first use so their decorators run.
        """
        self.kind = kind
        self.group = group
        self._builtins = tuple(builtins)
        self._factories: dict[str, Factory[T]] = {}
        self._entry_points: dict[str, EntryPoint] = {}
        self._discovered = False

    def register[F: Callable[..., Any]](self, name: str) -> Callable[[F], F]:
        """Return a decorator that registers a factory (usually a class) as *name*."""

        def decorator(factory: F) -> F:
            existing = self._factories.get(name)
            if existing is not None and existing is not factory:
                msg = f"{self.kind} {name!r} is already registered"
                raise RegistryError(msg)
            self._factories[name] = factory
            return factory

        return decorator

    def names(self) -> list[str]:
        """Return all available names (built-in and entry points), sorted."""
        self._discover()
        return sorted(self._factories.keys() | self._entry_points.keys())

    def __contains__(self, name: object) -> bool:
        """Whether *name* is available."""
        return name in self.names()

    def get(self, name: str) -> Factory[T]:
        """Return the factory for *name*, importing its entry point if needed."""
        self._discover()
        factory = self._factories.get(name)
        if factory is not None:
            return factory
        ep = self._entry_points.get(name)
        if ep is None:
            available = ", ".join(self.names()) or "none"
            msg = f"unknown {self.kind} {name!r} (available: {available})"
            raise RegistryError(msg)
        try:
            factory = ep.load()
        except Exception as exc:
            msg = f"failed to load {self.kind} {name!r} from {ep.value}: {exc}"
            raise RegistryError(msg) from exc
        self._factories[name] = factory
        return factory

    def create(self, name: str, /, **options: object) -> T:
        """Instantiate *name* with keyword *options*.

        Options are checked against the factory's signature first, so a typo in
        the config fails with a clear message instead of deep inside a
        constructor.
        """
        factory = self.get(name)
        try:
            signature = inspect.signature(factory)
        except ValueError:  # some builtins cannot be introspected; let the call decide
            return factory(**options)
        try:
            signature.bind(**options)
        except TypeError as exc:
            msg = f"invalid options for {self.kind} {name!r}: {exc}"
            raise RegistryError(msg) from exc
        return factory(**options)

    def _discover(self) -> None:
        if self._discovered:
            return
        self._discovered = True
        for module in self._builtins:
            importlib.import_module(module)
        if self.group is None:
            return
        for ep in entry_points(group=self.group):
            if ep.name in self._factories:
                logger.warning(
                    "ignoring entry point %s: %s %r is built in",
                    ep.value,
                    self.kind,
                    ep.name,
                )
                continue
            self._entry_points[ep.name] = ep
