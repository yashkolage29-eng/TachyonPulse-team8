"""Configurable, loopback-only HTTP health monitoring."""

from __future__ import annotations

import asyncio
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit
from collections.abc import Callable


@dataclass(frozen=True, slots=True)
class HealthCheckConfig:
    url: str
    interval_s: float = 5.0
    timeout_s: float = 1.0
    failure_threshold: int = 3

    def __post_init__(self) -> None:
        parsed = urlsplit(self.url)
        if parsed.scheme not in ("http", "https") or parsed.hostname not in (
            "localhost", "127.0.0.1", "::1"
        ):
            raise ValueError("health URL must use HTTP(S) on localhost")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("health URL cannot include credentials, query, or fragment")
        if not 0.1 <= self.interval_s <= 3600 or not 0.1 <= self.timeout_s <= 60:
            raise ValueError("interval_s must be 0.1..3600 and timeout_s 0.1..60")
        if not 1 <= self.failure_threshold <= 100:
            raise ValueError("failure_threshold must be 1..100")


@dataclass(frozen=True, slots=True)
class HealthSnapshot:
    healthy: bool | None = None
    consecutive_failures: int = 0
    unhealthy: bool = False
    checked_at: str | None = None
    status_code: int | None = None


Probe = Callable[[HealthCheckConfig], int | None]


def _probe(config: HealthCheckConfig) -> int | None:
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    request = urllib.request.Request(config.url, method="GET")
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(request, timeout=config.timeout_s) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code
    except (OSError, urllib.error.URLError, TimeoutError):
        return None


class HealthMonitor:
    """Poll one approved local endpoint and track consecutive failures."""

    def __init__(self, config: HealthCheckConfig, probe: Probe = _probe) -> None:
        self.config = config
        self._probe = probe
        self._snapshot = HealthSnapshot()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    @property
    def snapshot(self) -> HealthSnapshot:
        return self._snapshot

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="tachyon-health-monitor")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def _run(self) -> None:
        while not self._stop.is_set():
            code = await asyncio.to_thread(self._probe, self.config)
            healthy = code is not None and 200 <= code < 300
            failures = 0 if healthy else self._snapshot.consecutive_failures + 1
            self._snapshot = HealthSnapshot(
                healthy=healthy,
                consecutive_failures=failures,
                unhealthy=failures >= self.config.failure_threshold,
                checked_at=datetime.now(timezone.utc).isoformat(),
                status_code=code,
            )
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.config.interval_s)
            except TimeoutError:
                pass

    def to_payload(self) -> dict:
        return {"config": asdict(self.config), "status": asdict(self.snapshot), "running": self.running}
