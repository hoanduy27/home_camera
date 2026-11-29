"""Assemble and run the long-lived service from a :class:`~ipcam.config.Config`."""

import logging
from collections.abc import Callable, Collection
from typing import Any

from ipcam.app import build_dispatcher
from ipcam.config import CameraConfig, Config, ConfigError
from ipcam.detectors import Detector, DetectorContext, detectors
from ipcam.dispatcher import Dispatcher, DispatchResult
from ipcam.events import Event
from ipcam.frames import Key
from ipcam.gateways import MediaGateway, gateways
from ipcam.heartbeat import Heartbeat
from ipcam.pipeline import (
    TIMING_WINDOW,
    CameraStatus,
    CameraWorker,
    DetectorStage,
    EventLog,
    WiringError,
)
from ipcam.plugins import Plugin, PluginContext, plugins
from ipcam.registry import RegistryError
from ipcam.sources import FrameSource, sources

logger = logging.getLogger(__name__)


class Runtime:
    """Gateway, camera workers, dispatcher, event log and heartbeat.

    Everything is built (and validated) in the constructor; :meth:`start`
    launches threads, :meth:`stop` shuts them down.
    """

    def __init__(
        self,
        config: Config,
        *,
        dispatcher: Dispatcher | None = None,
        on_event: Callable[[Event, DispatchResult], None] | None = None,
        timing_window: int | None = TIMING_WINDOW,
    ) -> None:
        """Build all components; raises :class:`ConfigError` on bad component options.

        Args:
            config: The validated configuration.
            dispatcher: Use this instead of one built from ``config.notifiers``.
            on_event: Also called with every emitted event (e.g. by ``replay``).
            timing_window: Frames detector timings cover (``None``: all).
        """
        self.config = config
        self._on_event = on_event
        self._timing_window = timing_window
        self.dispatcher = dispatcher or build_dispatcher(config)
        self.events = EventLog(config.api.recent_events)
        self.gateway = self._build_gateway()
        self.workers: dict[str, CameraWorker] = {}
        for cam_id, cam in config.cameras.items():
            if cam.enabled:
                self.workers[cam_id] = self._build_worker(cam_id, cam)
        self.heartbeat = (
            Heartbeat(
                url=config.heartbeat.url,
                statuses=self.statuses,
                interval_s=config.heartbeat.interval_s,
                max_frame_age_s=config.heartbeat.max_frame_age_s,
            )
            if config.heartbeat.url
            else None
        )

    # ------------------------------------------------------------------ building
    def _build_gateway(self) -> MediaGateway | None:
        gw = self.config.gateway
        if gw is None:
            return None
        try:
            return gateways.create(gw.type, **gw.options)
        except (RegistryError, TypeError, ValueError) as exc:
            msg = f"gateway: {exc}"
            raise ConfigError(msg) from None

    def _build_worker(self, cam_id: str, cam: CameraConfig) -> CameraWorker:
        name = cam.name or cam_id
        url = cam.source.url
        if url is None:
            if self.gateway is None:  # pragma: no cover - prevented by config validation
                msg = f"cameras.{cam_id}: no source.url and no gateway"
                raise ConfigError(msg)
            url = self.gateway.stream_url(cam_id)
        source_type, source_options = cam.source.type, cam.source.options
        try:
            sources.get(source_type)
        except RegistryError as exc:
            msg = f"cameras.{cam_id}.source: {exc}"
            raise ConfigError(msg) from None

        def open_source() -> FrameSource:
            return sources.create(source_type, camera=cam_id, url=url, **source_options)

        stage = self._build_detectors(cam_id, cam, name)
        built: list[Plugin] = []
        for instance, pcfg in cam.plugins.items():
            if not pcfg.enabled:
                continue
            context = PluginContext(
                camera=cam_id, camera_name=name, name=instance, tz=self.config.tz
            )
            where = f"cameras.{cam_id}.plugins.{instance}"
            try:
                plugin = plugins.create(pcfg.type or instance, context, **pcfg.options)
            except (RegistryError, TypeError, ValueError) as exc:
                msg = f"{where}: {exc}"
                raise ConfigError(msg) from None
            missing = [k for k in plugin.requires if k not in stage.provides]
            if missing:
                raise ConfigError(_missing_message(where, missing))
            built.append(plugin)

        status = CameraStatus(
            camera=cam_id,
            name=name,
            plugins=[p.context.name for p in built],
            detectors={d.context.name: {} for d in stage.detectors},
        )
        return CameraWorker(
            status,
            open_source=open_source,
            plugins=built,
            detectors=stage,
            dispatch=self.dispatcher.dispatch,
            on_event=self._record,
            analysis_fps=cam.analysis_fps,
            secrets=self.config.secrets,
        )

    def _build_detectors(self, cam_id: str, cam: CameraConfig, name: str) -> DetectorStage:
        built: list[Detector] = []
        for instance, dcfg in cam.detectors.items():
            if not dcfg.enabled:
                continue
            context = DetectorContext(camera=cam_id, camera_name=name, name=instance)
            try:
                built.append(detectors.create(dcfg.type or instance, context, **dcfg.options))
            except (RegistryError, TypeError, ValueError) as exc:
                msg = f"cameras.{cam_id}.detectors.{instance}: {exc}"
                raise ConfigError(msg) from None
        try:
            return DetectorStage(built, timing_window=self._timing_window)
        except WiringError as exc:
            msg = f"cameras.{cam_id}.detectors: {exc}"
            raise ConfigError(msg) from None

    def _record(self, event: Event, result: DispatchResult) -> None:
        self.events.add(event, result)
        if self._on_event is not None:
            self._on_event(event, result)

    # ------------------------------------------------------------------ queries
    def statuses(self) -> list[CameraStatus]:
        """Current status of every camera."""
        return [w.status for w in self.workers.values()]

    def gateway_ready(self, camera: str) -> bool | None:
        """Ask the gateway whether *camera* is delivering (``None`` if unknown)."""
        return self.gateway.is_ready(camera) if self.gateway else None

    def dispatch(
        self, event: Event, *, force: bool = False, only: Collection[str] | None = None
    ) -> DispatchResult:
        """Dispatch an out-of-band event (e.g. a test alert) and record it."""
        result = self.dispatcher.dispatch(event, force=force, only=only)
        self.events.add(event, result)
        return result

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Start camera workers and the heartbeat."""
        for worker in self.workers.values():
            worker.start()
        if self.heartbeat is not None:
            self.heartbeat.start()
        logger.info(
            "running %d camera(s): %s; heartbeat %s",
            len(self.workers),
            ", ".join(self.workers) or "none",
            "on" if self.heartbeat else "off",
        )

    def stop(self) -> None:
        """Stop everything and release resources."""
        for worker in self.workers.values():
            worker.stop()
        if self.heartbeat is not None:
            self.heartbeat.stop()
        if self.gateway is not None:
            self.gateway.close()
        self.dispatcher.close()


def providers_of(key: Key[Any]) -> list[str]:
    """Names of the available detector types that provide *key*."""
    found = []
    for name in detectors.names():
        try:
            factory = detectors.get(name)
        except RegistryError:  # a broken third-party package; not a provider we can offer
            continue
        if key in getattr(factory, "provides", ()):
            found.append(name)
    return found


def _missing_message(where: str, missing: list[Key[Any]]) -> str:
    parts = []
    for key in missing:
        offer = ", ".join(providers_of(key)) or "none installed"
        parts.append(f"{key.name!r} (provided by: {offer})")
    return (
        f"{where} requires {'; '.join(parts)}, but no detector configured for this camera "
        "provides it; add one under the camera's `detectors:`"
    )
