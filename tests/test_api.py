"""API and poller tests against a temporary SQLite database. The poller is disabled so tests stay deterministic."""
import os
import tempfile
from datetime import datetime, timedelta, timezone

_dir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_dir, 'test.db')}"
os.environ["SENTINEL_DISABLE_POLLER"] = "1"

import httpx  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import metrics  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.poller import run_once  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_database() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def test_health_and_dashboard() -> None:
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        assert "Uptime Sentinel" in client.get("/").text


def test_create_list_and_delete_target() -> None:
    with TestClient(app) as client:
        created = client.post("/api/targets", json={"name": "Example", "url": "https://example.com/"})
        assert created.status_code == 201
        target_id = created.json()["id"]

        assert [t["name"] for t in client.get("/api/targets").json()] == ["Example"]

        assert client.delete(f"/api/targets/{target_id}").status_code == 204
        assert client.get("/api/targets").json() == []


def test_duplicate_url_is_rejected() -> None:
    with TestClient(app) as client:
        client.post("/api/targets", json={"name": "A", "url": "https://dup.example/"})
        second = client.post("/api/targets", json={"name": "B", "url": "https://dup.example/"})
        assert second.status_code == 409


def test_rejects_non_http_url_and_short_interval() -> None:
    with TestClient(app) as client:
        assert client.post("/api/targets", json={"name": "x", "url": "ftp://x.example/"}).status_code == 422
        bad_interval = {"name": "x", "url": "https://x.example/", "interval_seconds": 1}
        assert client.post("/api/targets", json=bad_interval).status_code == 422


@pytest.mark.asyncio
async def test_poller_probes_due_targets_and_stores_results() -> None:
    with TestClient(app) as client:
        client.post("/api/targets", json={"name": "Up", "url": "https://up.test/"})
        client.post("/api/targets", json={"name": "Down", "url": "https://down.test/"})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if request.url.host == "up.test" else 500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        probed = await run_once(SessionLocal, http, timeout=2)
    assert probed == 2

    with TestClient(app) as client:
        summary = {s["name"]: s for s in client.get("/api/summary").json()}
        assert summary["Up"]["up"] is True
        assert summary["Down"]["up"] is False
        assert summary["Down"]["uptime_percent"] == 0.0

        checks = client.get(f"/api/targets/{summary['Up']['id']}/checks").json()
        assert len(checks) == 1
        assert checks[0]["status_code"] == 200


@pytest.mark.asyncio
async def test_poller_skips_targets_that_are_not_due() -> None:
    with TestClient(app) as client:
        client.post("/api/targets", json={"name": "Later", "url": "https://later.test/", "interval_seconds": 300})

    async def probe_once(now: datetime) -> int:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as http:
            return await run_once(SessionLocal, http, timeout=2, now=lambda: now)

    start = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert await probe_once(start) == 1  # never checked, so it is due
    assert await probe_once(start + timedelta(seconds=60)) == 0  # interval is 300 seconds
    assert await probe_once(start + timedelta(seconds=301)) == 1  # due again


def test_metrics_endpoint_exposes_sentinel_series() -> None:
    metrics.record("Example", up=True, latency_ms=120.0)
    with TestClient(app) as client:
        body = client.get("/metrics").text
    assert 'sentinel_target_up{target="Example"} 1.0' in body
    assert "sentinel_check_latency_seconds_bucket" in body
