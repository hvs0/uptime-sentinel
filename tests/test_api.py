"""API and poller tests against a temporary SQLite database. The poller is disabled so tests stay deterministic."""
import os
import tempfile
from datetime import datetime, timedelta, timezone

_dir = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_dir, 'test.db')}"
os.environ["SENTINEL_DISABLE_POLLER"] = "1"
os.environ["SENTINEL_ADMIN_TOKEN"] = "synthetic-test-owner-token-only"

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
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        assert "Uptime Sentinel" in client.get("/").text


def test_create_list_and_delete_target() -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        created = client.post("/api/targets", json={"name": "Example", "url": "https://example.com/"})
        assert created.status_code == 201
        target_id = created.json()["id"]

        assert [t["name"] for t in client.get("/api/targets").json()] == ["Example"]

        assert client.delete(f"/api/targets/{target_id}").status_code == 204
        assert client.get("/api/targets").json() == []


def test_duplicate_url_is_rejected() -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        client.post("/api/targets", json={"name": "A", "url": "https://dup.example/"})
        second = client.post("/api/targets", json={"name": "B", "url": "https://dup.example/"})
        assert second.status_code == 409


def test_rejects_non_http_url_and_short_interval() -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        assert client.post("/api/targets", json={"name": "x", "url": "ftp://x.example/"}).status_code == 422
        bad_interval = {"name": "x", "url": "https://x.example/", "interval_seconds": 1}
        assert client.post("/api/targets", json=bad_interval).status_code == 422


@pytest.mark.asyncio
async def test_poller_probes_due_targets_and_stores_results() -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        client.post("/api/targets", json={"name": "Up", "url": "https://up.example.com/"})
        client.post("/api/targets", json={"name": "Down", "url": "https://down.example.com/"})

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if request.url.host == "up.example.com" else 500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        probed = await run_once(SessionLocal, http, timeout=2)
    assert probed == 2

    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        summary = {s["name"]: s for s in client.get("/api/summary").json()}
        assert summary["Up"]["up"] is True
        assert summary["Down"]["up"] is False
        assert summary["Down"]["uptime_percent"] == 0.0

        checks = client.get(f"/api/targets/{summary['Up']['id']}/checks").json()
        assert len(checks) == 1
        assert checks[0]["status_code"] == 200


@pytest.mark.asyncio
async def test_poller_skips_targets_that_are_not_due() -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        client.post("/api/targets", json={"name": "Later", "url": "https://later.example.com/", "interval_seconds": 300})

    async def probe_once(now: datetime) -> int:
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200))) as http:
            return await run_once(SessionLocal, http, timeout=2, now=lambda: now)

    start = datetime(2030, 1, 1, tzinfo=timezone.utc)
    assert await probe_once(start) == 1  # never checked, so it is due
    assert await probe_once(start + timedelta(seconds=60)) == 0  # interval is 300 seconds
    assert await probe_once(start + timedelta(seconds=301)) == 1  # due again


def test_metrics_endpoint_exposes_sentinel_series() -> None:
    metrics.record("Example", up=True, latency_ms=120.0)
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        body = client.get("/metrics").text
    assert 'sentinel_target_up{target="Example"} 1.0' in body
    assert "sentinel_check_latency_seconds_bucket" in body


def test_owner_token_fail_closed_and_private_read(monkeypatch) -> None:
    from app import config
    body = {"name": "Example", "url": "https://example.com/"}
    with TestClient(app) as client:
        assert client.get("/api/summary").status_code == 401
        denied = client.post("/api/targets", json=body)
        assert denied.status_code == 401
        assert denied.headers["cache-control"] == "no-store"
        assert client.delete("/api/targets/1").status_code == 401
        assert client.get("/api/config").json()["management_enabled"] is True
        monkeypatch.setattr(config, "ADMIN_TOKEN", "")
        assert client.post("/api/targets", json=body).status_code == 503
        monkeypatch.setattr(config, "PUBLIC_READ", True)
        assert client.get("/api/summary").json() == []
        assert client.get("/api/config").json()["management_enabled"] is False


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://169.254.169.254/", "https://192.168.0.1/",
    "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://224.0.0.1/",
    "https://example.com:8443/", "https://user:pass@example.com/",
    "https://example.com/?token=secret", "https://example.com/#secret",
])
def test_unsafe_url_rejected_without_probe(url) -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        assert client.post("/api/targets", json={"name": "Unsafe", "url": url}).status_code == 422
        assert client.get("/api/targets").json() == []


@pytest.mark.asyncio
async def test_deleted_target_removes_history_and_metrics_and_late_results() -> None:
    import asyncio
    from app.models import Check
    from sqlalchemy import select
    headers={"Authorization": "Bearer synthetic-test-owner-token-only"}
    with TestClient(app, headers=headers) as client:
        created=client.post("/api/targets",json={"name":"Race","url":"https://example.com/"}).json()
        target_id=created["id"]
        ready, release = asyncio.Event(), asyncio.Event()
        async def delayed(_request):
            ready.set()
            await release.wait()
            return httpx.Response(200)
        async with httpx.AsyncClient(transport=httpx.MockTransport(delayed)) as http:
            task=asyncio.create_task(run_once(SessionLocal,http,2))
            await ready.wait()
            assert client.delete(f"/api/targets/{target_id}").status_code==204
            release.set()
            assert await task==0
        with SessionLocal() as db:
            assert db.scalars(select(Check)).all()==[]
        other=client.post("/api/targets",json={"name":"Race","url":"https://example.org/"}).json()
        assert other["id"]!=target_id
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(200))) as http:
            assert await run_once(SessionLocal,http,2)==1
        assert len(client.get(f"/api/targets/{other['id']}/checks").json())==1
        assert client.delete(f"/api/targets/{other['id']}").status_code==204
        assert f'sentinel_target_up{{target="{other["id"]}"}}' not in client.get("/metrics").text
        with SessionLocal() as db:
            assert db.scalars(select(Check)).all()==[]


@pytest.mark.asyncio
async def test_completed_probe_stores_timestamp_and_stale_state() -> None:
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test-owner-token-only"}) as client:
        client.post("/api/targets",json={"name":"Old","url":"https://example.com/","interval_seconds":10})
        old=datetime.now(timezone.utc)-timedelta(hours=2)
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _:httpx.Response(503))) as http:
            assert await run_once(SessionLocal,http,2,now=lambda:old)==1
        item=client.get("/api/summary").json()[0]
        assert item["stale"] and item["up"] is False and item["sample_count"]==1
        assert item["error"]=="HTTP 503"


def test_lifespan_runs_real_scheduler_with_injected_network_fixture(monkeypatch):
    import time
    from app import config, poller
    from app.checker import CheckResult
    calls=[]
    async def probe(url, timeout):
        calls.append(url)
        return CheckResult(True,200,25,None)
    monkeypatch.setattr(poller,"check_public_url",probe)
    monkeypatch.setattr(config,"POLLER_DISABLED",False)
    monkeypatch.setattr(config,"POLL_SECONDS",0.02)
    with TestClient(app,headers={"Authorization":"Bearer synthetic-test-owner-token-only"}) as client:
        assert client.post("/api/targets",json={"name":"Scheduler","url":"https://example.com/"}).status_code==201
        for _ in range(100):
            rows=client.get("/api/summary").json()
            if rows and rows[0]["sample_count"]:
                break
            time.sleep(.02)
        assert rows[0]["up"] is True and rows[0]["sample_count"]==1
        assert calls==["https://example.com/"]


def test_legacy_orphan_ids_are_never_attached_to_new_targets():
    from app.models import Target, Check
    # A prior legacy DB may have orphan rows. Create a simulation by disabling foreign keys
    # within a separate raw connection, then re-enable; no real data is touched.
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        conn.exec_driver_sql("INSERT INTO checks(target_id, checked_at, up, latency_ms) VALUES (80, '2020-01-01 00:00:00', 1, 10)")
        conn.commit()
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
    with TestClient(app,headers={"Authorization":"Bearer synthetic-test-owner-token-only"}) as client:
        first=client.post("/api/targets",json={"name":"New","url":"https://example.com/"}).json()
        assert first["id"]>80 and client.get("/api/summary").json()[0]["sample_count"]==0
        client.delete(f"/api/targets/{first['id']}")
        second=client.post("/api/targets",json={"name":"New","url":"https://example.net/"}).json()
        assert second["id"]>first["id"]
