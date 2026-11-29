"""Route events to notifiers with severity filters, cooldowns and retries."""

import logging
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from ipcam.events import Event, Severity
from ipcam.notifiers.base import NotificationError, Notifier

logger = logging.getLogger(__name__)

DEFAULT_COOLDOWNS: Mapping[Severity, float] = {
    Severity.INFO: 300.0,
    Severity.WARNING: 300.0,
    Severity.CRITICAL: 30.0,
}


@dataclass(frozen=True, slots=True)
class Route:
    """A named notifier plus the minimum severity it receives."""

    name: str
    notifier: Notifier
    min_severity: Severity = Severity.INFO


@dataclass(frozen=True, slots=True)
class DispatchResult:
    """What happened to one event."""

    event: Event
    delivered: tuple[str, ...] = ()
    failed: Mapping[str, str] = field(default_factory=dict)
    """Route name → error message (safe to show; never contains secrets)."""
    skipped: tuple[str, ...] = ()
    """Routes whose ``min_severity`` is above the event's severity."""
    suppressed: bool = False
    """True when the event was dropped by its cooldown."""


class Dispatcher:
    """Deliver events to all matching routes in parallel.

    Cooldowns are per event key ``(camera, plugin, type)`` and per severity,
    and start only when at least one route delivered, so an outage does not
    swallow the next attempt. Retryable failures are retried with exponential
    backoff; a broken notifier never affects the others.
    """

    def __init__(  # noqa: PLR0913 - keyword-only tuning knobs
        self,
        routes: Sequence[Route],
        *,
        retries: int = 2,
        backoff_s: float = 2.0,
        cooldowns: Mapping[Severity, float] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Create a dispatcher; *monotonic* and *sleep* are injectable for tests."""
        names = [r.name for r in routes]
        if len(set(names)) != len(names):
            msg = f"duplicate route names: {names}"
            raise ValueError(msg)
        if retries < 0 or backoff_s < 0:
            msg = "retries and backoff_s must be >= 0"
            raise ValueError(msg)
        self.routes = tuple(routes)
        self._retries = retries
        self._backoff_s = backoff_s
        self._cooldowns = {**DEFAULT_COOLDOWNS, **(cooldowns or {})}
        self._monotonic = monotonic
        self._sleep = sleep
        self._last_sent: dict[tuple[str, str, str], float] = {}
        self._lock = threading.Lock()

    def dispatch(
        self, event: Event, *, force: bool = False, only: Collection[str] | None = None
    ) -> DispatchResult:
        """Deliver *event*.

        *force* bypasses the cooldown (e.g. test alerts); *only* restricts
        delivery to the named routes.
        """
        if only is not None:
            unknown = sorted(set(only) - {r.name for r in self.routes})
            if unknown:
                msg = f"unknown notifier(s): {', '.join(unknown)}"
                raise ValueError(msg)
        now = self._monotonic()
        with self._lock:
            previous = self._last_sent.get(event.key)
            cooldown = self._cooldowns[event.severity]
            if not force and previous is not None and now - previous < cooldown:
                logger.debug("suppressed %s by cooldown", event.key)
                return DispatchResult(event=event, suppressed=True)
            # Reserve the slot so concurrent duplicates are suppressed too.
            self._last_sent[event.key] = now

        candidates = [r for r in self.routes if only is None or r.name in only]
        targets = [r for r in candidates if event.severity >= r.min_severity]
        skipped = tuple(r.name for r in candidates if r not in targets)
        errors: list[str | None] = []
        if targets:
            with ThreadPoolExecutor(max_workers=len(targets)) as pool:
                errors = list(pool.map(lambda r: self._deliver(r, event), targets))

        delivered = tuple(r.name for r, err in zip(targets, errors, strict=True) if err is None)
        failed = {r.name: err for r, err in zip(targets, errors, strict=True) if err is not None}
        if not delivered:
            with self._lock:  # nothing went out: release the cooldown slot
                if self._last_sent.get(event.key) == now:
                    if previous is None:
                        del self._last_sent[event.key]
                    else:
                        self._last_sent[event.key] = previous
        for name, err in failed.items():
            logger.error("delivery of %s via %s failed: %s", event.type, name, err)
        if targets and not delivered:
            logger.critical("event %s (%s) reached NO notifier", event.type, event.id)
        return DispatchResult(event=event, delivered=delivered, failed=failed, skipped=skipped)

    def close(self) -> None:
        """Close all notifiers."""
        for route in self.routes:
            route.notifier.close()

    def _deliver(self, route: Route, event: Event) -> str | None:
        attempts = self._retries + 1
        for attempt in range(1, attempts + 1):
            try:
                route.notifier.send(event)
            except NotificationError as exc:
                if not exc.retryable or attempt == attempts:
                    return str(exc)
                logger.warning(
                    "%s: %s (attempt %d/%d), retrying", route.name, exc, attempt, attempts
                )
            except Exception as exc:  # noqa: BLE001 - one broken notifier must not stop the rest
                # Only the type: arbitrary exception text may embed URLs with tokens.
                return f"unexpected {type(exc).__name__}"
            else:
                return None
            self._sleep(self._backoff_s * 2 ** (attempt - 1))
        return "unreachable"  # pragma: no cover
