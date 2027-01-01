"""FastAPI entry point: the live profile WebSocket and capture comparisons.

Errors from HTTP routes use the envelope {"error": {"code", "message",
"retryable"}}, the same shape the dashboard's ApiError expects.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Literal, Protocol

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from tachyonpulse.api.stream import (
    CaptureFinished, ProfileUpdate, ProfileView, StreamError, StreamEvent,
)
from tachyonpulse.api.stream_hub import ProfileStreamHub
from tachyonpulse.contracts import ErrorDetail, to_json_dict
from tachyonpulse.profiles.diff import compare
from tachyonpulse.profiles.snapshot import ComparisonError, load_snapshot
from tachyonpulse.profiles.store import ProfileStore

_CAPTURE_ID = re.compile(r"[0-9a-f]{32}")

# docs/comparison-contract.md, "Errors"
_COMPARISON_STATUS = {
    "CAPTURE_NOT_FOUND": 404,
    "PROFILE_NOT_READY": 409,
    "INCOMPARABLE_CAPTURES": 422,
}


class ComparisonRequest(BaseModel):
    baseline_capture_id: str
    candidate_capture_id: str
    view: Literal["thread", "task"] = "thread"


def _error(status: int, detail: ErrorDetail) -> JSONResponse:
    return JSONResponse({"error": to_json_dict(detail)}, status_code=status)


class ProfileStreamProvider(Protocol):
    """Adapter implemented by the capture service when it is available."""

    def __call__(self, capture_id: str, view: ProfileView) -> AsyncIterator[StreamEvent]: ...


def create_app(
    stream_provider: ProfileStreamProvider | None = None,
    *,
    stream_hub: ProfileStreamHub | None = None,
    store: ProfileStore | None = None,
) -> FastAPI:
    """Build the API with either a stream provider or the built-in hub.

    store holds finished captures for comparisons; default ./artifacts, the
    CLI's default output folder.
    """
    if stream_provider is not None and stream_hub is not None:
        raise ValueError("pass stream_provider or stream_hub, not both")
    app = FastAPI(title="TachyonPulse API", version="1")
    app.state.profile_stream_hub = stream_hub
    app.state.profile_store = store or ProfileStore()
    app.state.profile_stream_provider = (
        stream_provider if stream_hub is None else stream_hub.subscribe
    )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Field names only: echoing input values back is not needed to fix a request.
        fields = sorted({".".join(str(p) for p in e["loc"][1:]) for e in exc.errors()})
        return _error(400, ErrorDetail("INVALID_REQUEST", f"invalid fields: {', '.join(fields)}", False))

    # Sync on purpose: reading and counting samples is blocking file work,
    # which FastAPI runs on its thread pool instead of the event loop.
    @app.post("/api/v1/comparisons")
    def create_comparison(body: ComparisonRequest, request: Request) -> JSONResponse:
        if body.baseline_capture_id == body.candidate_capture_id:
            return _error(400, ErrorDetail("INVALID_COMPARISON", "pick two different captures", False))
        store: ProfileStore = request.app.state.profile_store
        try:
            baseline = load_snapshot(store, body.baseline_capture_id, body.view)
            candidate = load_snapshot(store, body.candidate_capture_id, body.view)
            result = compare(baseline, candidate)
        except ComparisonError as e:
            return _error(_COMPARISON_STATUS.get(e.detail.code, 400), e.detail)
        return JSONResponse(to_json_dict(result))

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
