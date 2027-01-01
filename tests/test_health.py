import asyncio

import pytest
from fastapi.testclient import TestClient

from tachyonpulse.api.app import create_app
from tachyonpulse.api.health import HealthCheckConfig, HealthMonitor


def test_health_monitor_counts_failures_and_recovers():
    async def scenario():
        codes = iter([503, 503, 200])
        monitor = HealthMonitor(
            HealthCheckConfig("http://localhost:8000/health", interval_s=0.1,
                              timeout_s=0.2, failure_threshold=2),
            probe=lambda _config: next(codes, 200),
        )
        await monitor.start()
        for _ in range(200):
            if monitor.snapshot.unhealthy:
                break
            await asyncio.sleep(0.005)
        assert monitor.snapshot.unhealthy
        for _ in range(200):
            if monitor.snapshot.healthy:
                break
            await asyncio.sleep(0.005)
        assert monitor.snapshot.healthy and monitor.snapshot.consecutive_failures == 0
        await monitor.stop()
        assert not monitor.running

    asyncio.run(scenario())


def test_health_config_rejects_non_loopback_target():
    with pytest.raises(ValueError, match="localhost"):
        HealthCheckConfig("https://example.com/health")


def test_health_monitor_api_validates_and_reports_unconfigured_state():
    client = TestClient(create_app())
    assert client.get("/api/v1/health-monitor").status_code == 404
    response = client.post("/api/v1/health-monitor", json={"url": "http://example.com/health"})
    assert response.status_code == 422
    assert client.delete("/api/v1/health-monitor").status_code == 204
