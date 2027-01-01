import asyncio
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tachyonpulse.api.app import create_app
from tachyonpulse.api.stream import CaptureFinished, ProfileUpdate, StreamError
from tachyonpulse.api.stream_hub import ProfileStreamHub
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


def test_app_can_use_hub_as_its_stream_provider():
    async def seed(hub):
        await hub.publish(CAPTURE_ID, "thread", ProfileNode("live", 3))
        await hub.finish(CaptureSummary(
            capture_id=CAPTURE_ID, config=CaptureConfig(pid=123), status="completed",
            created_at=datetime.now(timezone.utc).isoformat(),
            finished_at=datetime.now(timezone.utc).isoformat(), sample_count=3,
        ))

    hub = ProfileStreamHub()
    asyncio.run(seed(hub))
    client = TestClient(create_app(stream_hub=hub))
    with client.websocket_connect(f"/api/v1/captures/{CAPTURE_ID}/stream") as ws:
        assert ws.receive_json()["profile"]["name"] == "live"
        assert ws.receive_json()["type"] == "summary"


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


def test_hub_reconnect_gets_latest_and_finish_summary():
    async def scenario():
        hub = ProfileStreamHub()
        await hub.publish(CAPTURE_ID, "task", ProfileNode("old", 1))
        await hub.publish(CAPTURE_ID, "task", ProfileNode("latest", 2))
        stream = hub.subscribe(CAPTURE_ID, "task")
        first = await anext(stream)
        assert first.profile.name == "latest"
        summary = CaptureSummary(
            capture_id=CAPTURE_ID, config=CaptureConfig(pid=123), status="completed",
            created_at=datetime.now(timezone.utc).isoformat(),
            finished_at=datetime.now(timezone.utc).isoformat(), sample_count=2,
        )
        await hub.finish(summary)
        final = await anext(stream)
        assert isinstance(final, CaptureFinished) and final.sequence == 2
        await stream.aclose()

    asyncio.run(scenario())


def test_hub_sends_sanitized_error_and_reconnect_recovers():
    async def scenario():
        hub = ProfileStreamHub()
        await hub.publish(CAPTURE_ID, "task", ProfileNode("root", 1))
        stream = hub.subscribe(CAPTURE_ID, "task")
        await anext(stream)
        waiting = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        await hub.fail(CAPTURE_ID)
        error = await waiting
        assert isinstance(error, StreamError)
        assert error.message == "profile snapshot is temporarily unavailable"
        await stream.aclose()

        await hub.publish(CAPTURE_ID, "task", ProfileNode("recovered", 2))
        reconnected = hub.subscribe(CAPTURE_ID, "task")
        update = await anext(reconnected)
        assert isinstance(update, ProfileUpdate) and update.profile.name == "recovered"
        await reconnected.aclose()

    asyncio.run(scenario())


def test_hub_polls_at_configured_cadence_and_stops_on_finish():
    async def scenario():
        hub = ProfileStreamHub(interval_s=0.01)
        reads = []

        async def read(_capture_id, _view):
            reads.append(None)
            return ProfileNode("root", len(reads))

        task = await hub.start_polling(CAPTURE_ID, "thread", read)
        await asyncio.sleep(0.035)
        summary = CaptureSummary(
            capture_id=CAPTURE_ID, config=CaptureConfig(pid=123), status="completed",
            created_at=datetime.now(timezone.utc).isoformat(),
            finished_at=datetime.now(timezone.utc).isoformat(), sample_count=len(reads),
        )
        await hub.finish(summary)
        assert task.cancelled()
        assert len(reads) >= 2
        stream = hub.subscribe(CAPTURE_ID, "thread")
        assert (await anext(stream)).type == "profile"
        assert (await anext(stream)).type == "summary"
        await stream.aclose()

    asyncio.run(scenario())


def test_slow_stream_subscriber_only_keeps_latest_snapshot():
    async def scenario():
        hub = ProfileStreamHub()
        stream = hub.subscribe(CAPTURE_ID, "thread")
        waiter = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        await hub.publish(CAPTURE_ID, "thread", ProfileNode("first", 1))
        await waiter
        started = time.perf_counter()
        for value in range(2, 1002):
            await hub.publish(CAPTURE_ID, "thread", ProfileNode("latest", value))
        elapsed_s = time.perf_counter() - started
        newest = await anext(stream)
        assert newest.profile.name == "latest" and newest.profile.value == 1001
        assert elapsed_s < 5, f"1,000 latest-only updates took {elapsed_s:.2f}s"
        await stream.aclose()

    asyncio.run(scenario())
