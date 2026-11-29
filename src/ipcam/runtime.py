"""Assemble and run the long-lived service from a :class:`~ipcam.config.Config`."""

import logging
from collections.abc import Collection

from ipcam.app import build_dispatcher
from ipcam.config import CameraConfig, Config, ConfigError
from ipcam.dispatcher import Dispatcher, DispatchResult
from ipcam.events import Event
from ipcam.gateways import MediaGateway, gateways
from ipcam.heartbeat import Heartbeat
from ipcam.motion import MotionDetector
from ipcam.pipeline import CameraStatus, CameraWorker, EventLog
from ipcam.plugins import Plugin, PluginContext, plugins
from ipcam.registry import RegistryError
from ipcam.sources import FrameSource, sources

logger = logging.getLogger(__name__)


class Runtime:
    """Gateway, camera workers, dispatcher, event log and heartbeat.

    Everything is built (and validated) in the constructor; :meth:`start`
    launches threads, :meth:`stop` shuts them down.
    """

    def __init__(self, config: Config, *, dispatcher: Dispatcher | None = None) -> None:
        """Build all components; raises :class:`ConfigError` on bad component options."""
        self.config = config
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

        built: list[Plugin] = []
        for instance, pcfg in cam.plugins.items():
            if not pcfg.enabled:
                continue
            context = PluginContext(
                camera=cam_id, camera_name=name, name=instance, tz=self.config.tz
            )
            try:
                built.append(plugins.create(pcfg.type or instance, context, **pcfg.options))
            except (RegistryError, TypeError, ValueError) as exc:
                msg = f"cameras.{cam_id}.plugins.{instance}: {exc}"
                raise ConfigError(msg) from None

        status = CameraStatus(camera=cam_id, name=name, plugins=[p.context.name for p in built])
        return CameraWorker(
            status,
            open_source=open_source,
            plugins=built,
            motion=MotionDetector(**cam.motion.model_dump()),
            dispatch=self.dispatcher.dispatch,
            on_event=self.events.add,
            analysis_fps=cam.analysis_fps,
        )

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
