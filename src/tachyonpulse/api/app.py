"""FastAPI entry point for the live profile WebSocket endpoint."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from typing import Literal
from typing import Protocol

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from tachyonpulse.api.stream import (
    CaptureFinished, ProfileUpdate, ProfileView, StreamError, StreamEvent,
)
from tachyonpulse.api.stream_hub import ProfileStreamHub
from tachyonpulse.api.comparisons import compare_captures
from tachyonpulse.profiles.store import ProfileStore

_CAPTURE_ID = re.compile(r"[0-9a-f]{32}")


class ComparisonRequest(BaseModel):
    baseline_capture_id: str
    candidate_capture_id: str
    view: Literal["thread", "task"] = "thread"


class ProfileStreamProvider(Protocol):
    """Adapter implemented by the capture service when it is available."""

    def __call__(self, capture_id: str, view: ProfileView) -> AsyncIterator[StreamEvent]: ...


def create_app(
    stream_provider: ProfileStreamProvider | None = None,
    *,
    stream_hub: ProfileStreamHub | None = None,
    profile_store: ProfileStore | None = None,
) -> FastAPI:
    """Build the API with either a stream provider or the built-in hub."""
    if stream_provider is not None and stream_hub is not None:
        raise ValueError("pass stream_provider or stream_hub, not both")
    app = FastAPI(title="TachyonPulse API", version="1")
    app.state.profile_stream_hub = stream_hub
    app.state.profile_stream_provider = (
        stream_provider if stream_hub is None else stream_hub.subscribe
    )
    app.state.profile_store = profile_store or ProfileStore()

    @app.post("/api/v1/comparisons")
    async def comparisons(request: ComparisonRequest) -> dict:
        ids = (request.baseline_capture_id, request.candidate_capture_id)
        if any(_CAPTURE_ID.fullmatch(capture_id) is None for capture_id in ids):
            raise HTTPException(status_code=422, detail="invalid capture_id")
        try:
            return compare_captures(app.state.profile_store, *ids, request.view)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="capture artifacts not found") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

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
