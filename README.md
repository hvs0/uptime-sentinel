# Uptime Sentinel

A small uptime monitor for cloud and DevOps workflows. A background poller probes each target on its own interval and stores the results. The service exposes a JSON API, a live dashboard and Prometheus metrics, and Docker Compose runs it alongside Prometheus.

## Features

- Add, list and delete HTTP targets, each with its own check interval.
- Concurrent probes. A slow or dead target does not delay the others.
- Network errors and HTTP 4xx or 5xx responses are recorded as down, not as crashes.
- Uptime percentage over the last 100 checks, and the latency of the latest check.
- Prometheus metrics at `/metrics`: current status, a latency histogram and a counter of checks by outcome.
- Results live in SQLite on a Docker volume, so they survive restarts.

## Architecture

```
dashboard (/) ──┐
                ├── FastAPI ── poller (asyncio, every 15 s) ── targets over HTTP
Prometheus ─────┘      │
  (scrapes /metrics)   └── SQLite (checks, targets)
```

- `app/checker.py` performs one probe and has no database code, so it is easy to test.
- `app/poller.py` finds the targets that are due, probes them concurrently and writes the results. Database calls run in worker threads so they do not block the event loop.
- `app/metrics.py` owns the Prometheus series.

## Live demo

- Dashboard: https://uptime-sentinel-5w76.onrender.com
- Health: https://uptime-sentinel-5w76.onrender.com/api/health
- Metrics: https://uptime-sentinel-5w76.onrender.com/metrics

Hosted on Render's free web plan. Results are kept in SQLite on the instance's disk, so they reset when the instance restarts. Free instances also spin down when idle, which pauses the poller until the next request.

## Run it

```bash
docker compose up --build
```

- Dashboard: http://localhost:8000
- Metrics: http://localhost:8000/metrics
- Prometheus: http://localhost:9090

## Run the tests

```bash
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -q
```

The tests use a temporary SQLite database and `httpx.MockTransport`, so they need no network access.

## API

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/api/targets` | List targets. |
| POST | `/api/targets` | Body `{"name", "url", "interval_seconds"}`. Returns 201, or 409 for a duplicate URL. |
| DELETE | `/api/targets/{id}` | Remove a target and its results. |
| GET | `/api/targets/{id}/checks?limit=50` | Recent results, newest first. |
| GET | `/api/summary` | Latest status, latency and uptime for every target. |
| GET | `/api/health` | Liveness probe. |
| GET | `/metrics` | Prometheus exposition format. |

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./sentinel.db` | SQLAlchemy URL. |
| `SENTINEL_POLL_SECONDS` | `15` | How often the poller looks for due targets. |
| `SENTINEL_CHECK_TIMEOUT_SECONDS` | `5` | Timeout for each probe. |
| `SENTINEL_DISABLE_POLLER` | `0` | Set to `1` to run the API without probing. |

## Design notes

- A target is due when its last check is older than its interval, so the interval is respected even if a poll cycle runs late.
- The poller catches and logs errors from each cycle and keeps running, so one bad cycle does not stop monitoring.
- Target URLs are unique. A duplicate returns 409 instead of creating a second row.
- The schema is created on startup with `create_all`. Use migrations before changing it in a shared deployment.
- The container runs as a non-root user and has a health check.
