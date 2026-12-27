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

## Capture CLI

Samples a running Python 3.15 process from outside, without restarting or changing it. Start the target with the Python build this project pins (`.python-version`).

```sh
sudo .venv/bin/tachyonpulse capture --pid <pid>
sudo .venv/bin/tachyonpulse capture --pid <pid> --duration-s 30 --sample-rate-hz 200
sudo .venv/bin/tachyonpulse capture --pid <pid> --mode cpu
```

macOS needs `sudo` to read another process. The files are then owned by root; take them back with `sudo chown -R "$USER" artifacts`.

| Flag | Default | Meaning |
|---|---|---|
| `--pid` | required | process to sample |
| `--duration-s` | 10 | seconds to sample, 1-60 |
| `--sample-rate-hz` | 100 | samples per second, 1-1000 |
| `--mode` | `wall` | `wall`: every thread, including waiting ones. `cpu`: only threads on a CPU |
| `--include-async` / `--no-include-async` | on (off in `cpu` mode) | also collect asyncio task stacks; cannot be combined with `cpu` |
| `--out` | `./artifacts` | output folder |

### Output

Each capture writes to `<out>/<capture_id>/`:

- `summary.json`: settings, status, effective rate, dropped samples, warnings and any error.
- `samples.ndjson.gz`: one JSON record per line. Read it with `gunzip -c samples.ndjson.gz | head -1`.

In the printed summary, `dropped` counts ticks whose stack could not be read after 3 attempts, and `late` counts ticks that missed their deadline. An idle process gives few or no samples in `cpu` mode; that is correct.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | completed |
| 1 | runtime failure, for example `ATTACH_DENIED` or `TARGET_NOT_FOUND` |
| 2 | invalid flags or an unsupported combination |
| 130 | interrupted with Ctrl-C |

If the target exits mid-capture, the samples taken so far are kept. Ctrl-C discards the samples and writes only `summary.json`.

### Troubleshooting

- `ATTACH_DENIED`: run with `sudo`.
- `TARGET_NOT_FOUND`: the PID is wrong or the process has exited.
- `UNSUPPORTED_CAPABILITY`: the target is not a supported Python build, or `cpu` was combined with `--include-async`.
- `warning: effective rate ...`: the sampler could not keep up; lower `--sample-rate-hz`.
