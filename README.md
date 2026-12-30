# Uptime Sentinel

Self-hostable HTTP availability monitor: per-target intervals, asynchronous bounded probes, SQLite history, a responsive dashboard and Prometheus metrics. **A recorded check is an observation, not an uptime guarantee.** No provider or subscription is necessary.

## Live demo status

The existing Render deployment is documented at https://uptime-sentinel-5w76.onrender.com. It was deployed from an earlier version; this branch does **not** update it. Free web instances can sleep (monitoring pauses) and ephemeral disk can reset SQLite. Treat its health endpoint as liveness, not reliable continuous monitoring. Do not publicly expose the earlier unauthenticated target-management build.

## Run locally

Generate an owner token (keep it only in your shell/secrets manager, never commit or share it):

```bash
export SENTINEL_ADMIN_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
docker compose up --build
```

On Windows PowerShell set `$env:SENTINEL_ADMIN_TOKEN = (python -c "import secrets; print(secrets.token_urlsafe(32))")` first. Use that token in the dashboard's Owner access field. The input is cleared after connecting; the token stays in current tab memory, never in browser storage or a URL. If no token is configured, target management and private views fail closed (503). An invalid token receives 401.

- Dashboard http://localhost:8000
- Health http://localhost:8000/api/health
- Prometheus http://localhost:9090 (local Compose only; both published ports bind loopback)
- Metrics http://localhost:8000/metrics (Compose explicitly enables read-only numeric metrics)
- API docs http://localhost:8000/docs

Without Docker:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Use one application process/worker per database. Multi-instance scheduling and distributed locks are not implemented. For private deployments use HTTPS and provider-managed secrets. Public read views or metrics require explicit opt-in; don't publish target names/URLs that contain confidential information.

## How it works

```
Dashboard / bearer-auth API ── FastAPI ── SQLite targets + checks
                                  │
                           bounded poll loop
                                  │
                 validate URL → resolve DNS → reject nonpublic answers
                                  │
                     connect numeric IP; Host + TLS SNI preserved
                                  │
                  direct response headers → persist result → metrics
```

- Only standard-port public HTTP(S), no credentials, query or fragment in target URLs. DNS checked at every production probe. Every resolved address must be globally routable and non-special-use; redirects not followed; DNS pinned to validated numeric IP with TLS hostname verification; no environment proxy/cookies or response body download. Only direct 2xx is up; 3xx/4xx/5xx and network/safety failures are down with a bounded reason. Use network-level egress controls for defense in depth, especially in a hosted multi-tenant environment.
- Maximum 50 targets and 8 concurrent probes; request deadline covers DNS and header arrival. The loop scans due targets at each wake, records each completion independently, and sleeps after the batch, so scheduling may be later under load. The dashboard distinguishes last observation from stale/unknown state.
- SQLite foreign keys enabled, deletion cascades recorded checks. A new additive ID-sequence table prevents reusing target IDs, including legacy orphan-check IDs. **Backup before upgrading.** Startup migration adds an indexed retention rule: retain only the latest 1,000 checks per target, remove unattached legacy orphan checks (after preserving the high-water target ID), and prune old rows atomically with each new check. No target is deleted, and the latest 100-check summary remains unchanged. At most 50,000 active history rows (50 targets × 1,000). Existing databases above 50 targets fail closed with a clear startup error; back up and reduce targets deliberately before release. The migration is idempotent but old history beyond retention is intentionally removed after upgrade; export it first if needed. Existing historical corruption cannot be reconstructed. This change does not run against any live database.
- The dashboard shows the last 100 observed checks as a percentage and last latency, sample count, timestamp and recent history. Pending and stale observations never appear as current healthy. Uptime is a check ratio, not time-weighted uptime.
- Metrics use numeric target IDs, avoiding colliding display-name series. Target gauge and last-check timestamp restore from persisted results; latency histogram and check counter are process-local since restart. Deleting a target removes its current series. Alert on fresh failure **and** stale/no-data separately using `sentinel_target_last_check_timestamp_seconds`; a last-up gauge by itself is not a freshness indicator.

## API

| Method | Path | Access |
|---|---|---|
| GET | `/api/health`, `/api/config` | public liveness / safe configuration |
| GET | `/api/access` | owner token verification |
| GET | `/api/targets`, `/api/summary`, `/api/targets/{id}/checks?limit=50` | owner or explicit public read |
| POST | `/api/targets` | owner; JSON name/url/interval_seconds |
| DELETE | `/api/targets/{id}` | owner; removes target and history |
| GET | `/metrics` | owner or explicit public metrics |

Supply `Authorization: Bearer <owner token>` on protected API requests. Duplicate URLs or the configured target limit produce 409. Invalid and unsafe URLs produce 422. Private responses are no-store/noindex.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| DATABASE_URL | sqlite:///./sentinel.db | SQLite URL; Compose uses persistent /data volume |
| SENTINEL_ADMIN_TOKEN | unset | owner bearer token, minimum 24 characters, strong random 32-byte token recommended |
| SENTINEL_PUBLIC_READ | 0 | explicit public target dashboard/history opt-in |
| SENTINEL_PUBLIC_METRICS | 0 | explicit public numeric metrics opt-in (local Compose 1) |
| SENTINEL_POLL_SECONDS | 15 | finite wake interval, 1–300 seconds |
| SENTINEL_CHECK_TIMEOUT_SECONDS | 5 | finite per-probe DNS + HTTP deadline, 0.1–60 seconds |
| SENTINEL_DISABLE_POLLER | 0 | 1 pauses probes without erasing data |

## Tests

```bash
pytest -q
# Optional real browser smoke (synthetic HTTP probes, actual Uvicorn and SQLite):
pip install -r requirements-browser.txt
python -m playwright install chromium
python tests/browser_smoke.py
```

The browser smoke exercises 320/390/768/1440 widths, owner login, target creation, scheduled fixture results, history, token clear, live synthetic token revocation and late response isolation, real process restart, metric restoration and deletion. No network target probes in tests. The CI runs the browser smoke, builds the Docker image, validates Compose and checks an actual Prometheus scrape from the container. The installed browser can be selected using `REPOFLOW_CHROMIUM` and the server's Python using `SENTINEL_TEST_PYTHON` for local test environments.

**Hosting:** no live migration, deployment, token, external alert channel or paid provider is activated by this repository change. Render Free is a demonstration, not a 24/7 uptime monitor.
