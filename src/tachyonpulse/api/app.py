"""FastAPI entry point for capture comparisons and profile streaming."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Literal
from typing import Protocol

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse

from tachyonpulse.api.stream import (
    CaptureFinished, ProfileUpdate, ProfileView, StreamError, StreamEvent,
)
from tachyonpulse.api.stream_hub import ProfileStreamHub
from tachyonpulse.api.health import HealthCheckConfig, HealthMonitor
from tachyonpulse.contracts import ErrorDetail, to_json_dict
from tachyonpulse.profiles.diff import compare
from tachyonpulse.profiles.snapshot import ComparisonError, load_snapshot
from tachyonpulse.profiles.store import ProfileStore

_CAPTURE_ID = re.compile(r"[0-9a-f]{32}")
_COMPARISON_STATUS = {
    "CAPTURE_NOT_FOUND": 404,
    "PROFILE_NOT_READY": 409,
    "INCOMPARABLE_CAPTURES": 422,
}


class ComparisonRequest(BaseModel):
    baseline_capture_id: str
    candidate_capture_id: str
    view: Literal["thread", "task"] = "thread"


class HealthMonitorRequest(BaseModel):
    url: str
    interval_s: float = Field(default=5.0, ge=0.1, le=3600)
    timeout_s: float = Field(default=1.0, ge=0.1, le=60)
    failure_threshold: int = Field(default=3, ge=1, le=100)


class ProfileStreamProvider(Protocol):
    """Adapter implemented by the capture service when it is available."""

    def __call__(self, capture_id: str, view: ProfileView) -> AsyncIterator[StreamEvent]: ...


def create_app(
    stream_provider: ProfileStreamProvider | None = None,
    *,
    stream_hub: ProfileStreamHub | None = None,
    store: ProfileStore | None = None,
) -> FastAPI:
    """Build the API with a shared ProfileStore and a stream provider or hub."""
    if stream_provider is not None and stream_hub is not None:
        raise ValueError("pass stream_provider or stream_hub, not both")
    app = FastAPI(title="TachyonPulse API", version="1")
    app.state.profile_stream_hub = stream_hub
    app.state.profile_stream_provider = (
        stream_provider if stream_hub is None else stream_hub.subscribe
    )
    app.state.profile_store = store or ProfileStore()
    app.state.health_monitor = None

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = sorted({".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()})
        detail = ErrorDetail("INVALID_REQUEST", f"invalid fields: {', '.join(fields)}", False)
        return JSONResponse({"error": to_json_dict(detail)}, status_code=400)

    @app.post("/api/v1/comparisons")
    def comparisons(body: ComparisonRequest, request: Request) -> JSONResponse:
        if body.baseline_capture_id == body.candidate_capture_id:
            detail = ErrorDetail("INVALID_COMPARISON", "pick two different captures", False)
            return JSONResponse({"error": to_json_dict(detail)}, status_code=400)
        try:
            baseline = load_snapshot(request.app.state.profile_store, body.baseline_capture_id, body.view)
            candidate = load_snapshot(request.app.state.profile_store, body.candidate_capture_id, body.view)
            result = compare(baseline, candidate)
        except ComparisonError as exc:
            status = _COMPARISON_STATUS.get(exc.detail.code, 400)
            return JSONResponse({"error": to_json_dict(exc.detail)}, status_code=status)
        return JSONResponse(to_json_dict(result))

    @app.post("/api/v1/health-monitor")
    async def configure_health_monitor(body: HealthMonitorRequest) -> dict:
        try:
            config = HealthCheckConfig(**body.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        previous: HealthMonitor | None = app.state.health_monitor
        if previous is not None:
            await previous.stop()
        monitor = HealthMonitor(config)
        app.state.health_monitor = monitor
        await monitor.start()
        return monitor.to_payload()

    @app.get("/api/v1/health-monitor")
    async def health_monitor_status() -> dict:
        monitor: HealthMonitor | None = app.state.health_monitor
        if monitor is None:
            raise HTTPException(status_code=404, detail="health monitor is not configured")
        return monitor.to_payload()

    @app.delete("/api/v1/health-monitor", status_code=204)
    async def stop_health_monitor() -> Response:
        monitor: HealthMonitor | None = app.state.health_monitor
        if monitor is not None:
            await monitor.stop()
            app.state.health_monitor = None
        return Response(status_code=204)

    @app.websocket("/api/v1/captures/{capture_id}/stream")
    async def profile_stream(websocket: WebSocket, capture_id: str) -> None:
        if _CAPTURE_ID.fullmatch(capture_id) is None:
            await websocket.close(code=1008, reason="invalid capture_id")
            return

        view_value = websocket.query_params.get("view", "thread")
        if view_value not in ("thread", "task"):
            await websocket.close(code=1008, reason="view must be thread or task")
            return
        view: ProfileView = view_value  # validated above

        provider: ProfileStreamProvider | None = getattr(
            websocket.app.state, "profile_stream_provider", None
        )
        if provider is None:
            await websocket.close(code=1013, reason="profile stream is not connected")
            return

        await websocket.accept()
        last_sequence = 0
        try:
            async for event in provider(capture_id, view):
                if event.capture_id != capture_id:
                    await websocket.close(code=1011, reason="stream capture_id mismatch")
                    return
                if event.sequence <= last_sequence:
                    await websocket.close(code=1011, reason="stream sequence must increase")
                    return
                if isinstance(event, ProfileUpdate) and event.view != view:
                    await websocket.close(code=1011, reason="stream view mismatch")
                    return
                await websocket.send_json(event.to_payload())
                last_sequence = event.sequence
                if isinstance(event, (CaptureFinished, StreamError)):
                    return
        except WebSocketDisconnect:
            return
        except Exception:
            # Do not leak backend paths, process output, or stack traces to clients.
            await websocket.close(code=1011, reason="profile stream failed")

    return app


app = create_app()
