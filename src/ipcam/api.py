"""REST API (FastAPI). OpenAPI schema at ``/openapi.json``, Swagger UI at ``/docs``.

Every endpoint except ``/health`` requires ``Authorization: Bearer <api.token>``.
Snapshots show the inside of the home: keep the API on the LAN/tailnet only.
"""

import hmac
import time
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from ipcam import __version__
from ipcam.events import Event, Severity
from ipcam.registry import Registry
from ipcam.runtime import Runtime

TEST_MESSAGE = "This is a test. If you received it, alerts reach this channel."


# --------------------------------------------------------------------------- models
class CameraHealth(BaseModel):
    """Per-camera liveness."""

    connected: bool
    frame_age_s: float | None = Field(description="Seconds since the last analysed frame")
    analysis_failing_s: float | None = Field(
        default=None,
        description="Seconds a detector or plugin has failed on every frame (null if healthy)",
    )


class Health(BaseModel):
    """Service liveness.

    ``degraded`` when any camera is not delivering frames, or its analysis has
    failed on every frame for longer than ``heartbeat.max_frame_age_s``.
    """

    status: Literal["ok", "degraded"]
    version: str
    cameras: dict[str, CameraHealth]


class CameraOut(BaseModel):
    """A camera and its live state."""

    id: str
    name: str
    connected: bool
    gateway_ready: bool | None = Field(
        description="Gateway reports the camera delivering video (null if unknown)"
    )
    frames_analyzed: int
    frame_age_s: float | None
    last_frame_time: datetime | None
    last_error: str | None = Field(
        description="Last stream error, or the failing detectors on the latest frame"
    )
    reconnects: int
    detectors: dict[str, dict[str, Any]] = Field(
        description="Each detector instance's latest status (e.g. `motion.last_moving`), "
        "in the order they run"
    )
    plugins: list[str]


class EventOut(BaseModel):
    """An ``ipcam.event/v1`` event plus its delivery outcome."""

    model_config = {"extra": "allow"}

    schema_: str = Field(alias="schema")
    id: str
    time: datetime
    camera: str
    plugin: str
    type: str
    severity: str
    title: str
    message: str
    data: dict[str, Any]
    has_snapshot: bool
    subject: str | None = Field(
        default=None, description="e.g. `track:7`; part of the cooldown key"
    )
    delivered: list[str]
    failed: dict[str, str]
    suppressed: bool


class TestNotifyIn(BaseModel):
    """Options for a test alert."""

    severity: Literal["info", "warning", "critical"] = "critical"
    notifiers: list[str] | None = Field(
        default=None, description="Only these notifiers (default: all enabled)"
    )
    snapshot: bool = Field(default=True, description="Attach the bundled test image")


class TestNotifyOut(BaseModel):
    """What happened to the test alert."""

    delivered: list[str]
    skipped: list[str]
    failed: dict[str, str]


class ErrorOut(BaseModel):
    """Error response."""

    detail: str


AUTH_ERRORS: dict[int | str, dict[str, Any]] = {
    401: {"model": ErrorOut, "description": "Missing or invalid bearer token"},
}


# --------------------------------------------------------------------------- wiring
bearer = HTTPBearer(auto_error=False, description="The `api.token` from the config")


def get_runtime(request: Request) -> Runtime:
    """The :class:`Runtime` this app serves."""
    return request.app.state.runtime


RuntimeDep = Annotated[Runtime, Depends(get_runtime)]


def require_token(
    runtime: RuntimeDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    """Reject requests without the configured bearer token (constant-time compare)."""
    token = runtime.config.api.token or ""
    if not token or credentials is None or not hmac.compare_digest(credentials.credentials, token):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "missing or invalid bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )


public = APIRouter()
protected = APIRouter(dependencies=[Depends(require_token)], responses=AUTH_ERRORS)


# --------------------------------------------------------------------------- routes
@public.get("/health", tags=["health"], summary="Service liveness")
def health(runtime: RuntimeDep) -> Health:
    """Per-camera liveness; no authentication (used by Docker)."""
    now = time.monotonic()
    limit = runtime.config.heartbeat.max_frame_age_s
    cams = {
        s.camera: CameraHealth(
            connected=s.connected,
            frame_age_s=_round(s.frame_age(now)),
            analysis_failing_s=_round(s.failing_for(now)),
        )
        for s in runtime.statuses()
    }
    ok = all(
        c.connected and (c.analysis_failing_s is None or c.analysis_failing_s <= limit)
        for c in cams.values()
    )
    return Health(status="ok" if ok else "degraded", version=__version__, cameras=cams)


@protected.get("/cameras", tags=["cameras"], summary="List cameras with live status")
def list_cameras(runtime: RuntimeDep) -> list[CameraOut]:
    """All enabled cameras, with gateway readiness and analysis state."""
    now = time.monotonic()
    return [
        CameraOut(
            id=s.camera,
            name=s.name,
            connected=s.connected,
            gateway_ready=runtime.gateway_ready(s.camera),
            frames_analyzed=s.frames_analyzed,
            frame_age_s=_round(s.frame_age(now)),
            last_frame_time=s.last_frame_time,
            last_error=s.last_error,
            reconnects=s.reconnects,
            detectors=s.detectors,
            plugins=s.plugins,
        )
        for s in runtime.statuses()
    ]


@protected.get(
    "/cameras/{camera_id}/snapshot",
    tags=["cameras"],
    summary="Latest analysed frame as JPEG",
    response_class=Response,
    responses={
        200: {"content": {"image/jpeg": {}}, "description": "JPEG image"},
        404: {"model": ErrorOut, "description": "Unknown camera"},
        503: {"model": ErrorOut, "description": "No frame received yet"},
    },
)
def snapshot(camera_id: str, runtime: RuntimeDep) -> Response:
    """The most recent frame the camera's worker analysed."""
    worker = runtime.workers.get(camera_id)
    if worker is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown camera {camera_id!r}")
    frame = worker.latest_frame()
    if frame is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "no frame received yet")
    return Response(frame.jpeg(), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@protected.get("/events", tags=["events"], summary="Recent events, newest first")
def events(
    runtime: RuntimeDep,
    limit: Annotated[int, Query(ge=1, le=1000)] = 50,
    camera: str | None = None,
) -> list[EventOut]:
    """Events emitted by plugins and test alerts, with their delivery outcome."""
    records = runtime.events.recent(runtime.events.size)
    if camera is not None:
        records = [r for r in records if r.event.camera == camera]
    return [EventOut.model_validate(r.to_dict()) for r in records[:limit]]


@protected.post(
    "/notify/test",
    tags=["notifications"],
    summary="Send a test alert (same as `ipcam test-notify`)",
    responses={400: {"model": ErrorOut, "description": "Unknown notifier"}},
)
def notify_test(
    request: Request, runtime: RuntimeDep, body: TestNotifyIn | None = None
) -> TestNotifyOut:
    """Bypasses cooldowns; the result lists each notifier's outcome."""
    body = body or TestNotifyIn()
    event = Event(
        camera="test",
        plugin="api",
        type="test.notification",
        severity=Severity.parse(body.severity),
        title="ipcam test alert",
        message=TEST_MESSAGE,
        snapshot=request.app.state.test_snapshot if body.snapshot else None,
    )
    try:
        result = runtime.dispatch(event, force=True, only=body.notifiers)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from None
    return TestNotifyOut(
        delivered=list(result.delivered), skipped=list(result.skipped), failed=dict(result.failed)
    )


@protected.get("/plugins", tags=["system"], summary="Available components in every registry")
def list_plugins() -> dict[str, list[str]]:
    """Names in each registry (built-ins and installed entry points)."""
    return {f"{kind}s": registry.names() for kind, registry in Registry.all().items()}


# --------------------------------------------------------------------------- app
def create_app(runtime: Runtime, *, test_snapshot: bytes | None = None) -> FastAPI:
    """Build the API for a :class:`Runtime`."""
    app = FastAPI(
        title="ipcam",
        version=__version__,
        summary="Ambient home safety monitoring",
        description=(
            "Camera status, snapshots, recent events and test alerts. "
            "Authorize with the `api.token` from the config (button on the right); "
            "only `/health` is public."
        ),
        openapi_tags=[
            {"name": "health", "description": "Liveness for Docker and monitoring"},
            {"name": "cameras", "description": "Cameras, live status and snapshots"},
            {"name": "events", "description": "Recently emitted events"},
            {"name": "notifications", "description": "Test the alert path"},
            {"name": "system", "description": "Installed components"},
        ],
    )
    app.state.runtime = runtime
    app.state.test_snapshot = test_snapshot
    app.include_router(public)
    app.include_router(protected)
    return app


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 1)
