from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tachyonpulse.api.app import create_app
from tachyonpulse.api.stream import CaptureFinished, ProfileUpdate
from tachyonpulse.contracts import CaptureConfig, CaptureSummary, ProfileNode


CAPTURE_ID = "a" * 32


class FakeProvider:
    def __call__(self, capture_id, view):
        async def events():
            yield ProfileUpdate(1, capture_id, view, ProfileNode("root", 1))
            yield CaptureFinished(2, capture_id, CaptureSummary(
                capture_id=capture_id,
                config=CaptureConfig(pid=123),
                status="completed",
                created_at=datetime.now(timezone.utc).isoformat(),
                finished_at=datetime.now(timezone.utc).isoformat(),
                sample_count=1,
            ))
        return events()


def test_stream_sends_profile_then_terminal_summary():
    client = TestClient(create_app(FakeProvider()))
    with client.websocket_connect(f"/api/v1/captures/{CAPTURE_ID}/stream?view=task") as ws:
        profile = ws.receive_json()
        summary = ws.receive_json()

    assert profile["type"] == "profile"
    assert profile["sequence"] == 1 and profile["view"] == "task"
    assert profile["profile"] == {"name": "root", "value": 1, "children": []}
    assert summary["type"] == "summary" and summary["sequence"] == 2
    assert summary["summary"]["status"] == "completed"


@pytest.mark.parametrize("path", [
    "/api/v1/captures/not-a-capture/stream",
    f"/api/v1/captures/{CAPTURE_ID}/stream?view=bad",
])
def test_invalid_stream_request_closes_with_policy_error(path):
    client = TestClient(create_app(FakeProvider()))
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(path):
            pass
    assert exc.value.code == 1008


def test_stream_without_capture_provider_closes_temporarily_unavailable():
    client = TestClient(create_app())
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect(f"/api/v1/captures/{CAPTURE_ID}/stream"):
            pass
    assert exc.value.code == 1013
