# TachyonPulse-team8

## Setup

Requires [uv](https://docs.astral.sh/uv/) and Python 3.15.

```sh
uv sync
uv run pytest
```

## Target simulator

A local-only FastAPI app for the profiler to attach to. It listens on `127.0.0.1:8001`; set `SIMULATOR_PORT` to change the port.

```sh
uv run python -m simulator.app
curl 127.0.0.1:8001/health   # {"status":"ok","pid":<pid to attach to>}
curl 127.0.0.1:8001/normal
```
