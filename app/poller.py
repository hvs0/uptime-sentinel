"""Bounded single-process polling. Actual persisted outcomes own the metrics."""
import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from . import config, metrics
from .checker import CheckResult, check_url, check_public_url
from .models import Check, Target

log = logging.getLogger("sentinel.poller")
mutation_lock = threading.RLock()


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _load_due(session_factory: sessionmaker[Session], now: datetime) -> list[tuple[int, str, datetime]]:
    with session_factory() as db:
        targets = db.scalars(select(Target).order_by(Target.id)).all()
        last_checked = dict(db.execute(select(Check.target_id, func.max(Check.checked_at)).group_by(Check.target_id)).all())
        return [(t.id, t.url, t.created_at) for t in targets
                if t.id not in last_checked or _as_utc(last_checked[t.id]) + timedelta(seconds=t.interval_seconds) <= now]


def _save(session_factory, target_id, url, created_at, result, now) -> bool:
    # Recheck identity under the same lock as deletion; discard a late result for a removed/replaced target.
    with mutation_lock, session_factory() as db:
        target = db.get(Target, target_id)
        if not target or target.url != url or target.created_at != created_at:
            return False
        db.add(Check(target_id=target_id, checked_at=now, up=result.up,
                     status_code=result.status_code, latency_ms=result.latency_ms, error=result.error))
        db.commit()
        metrics.record(str(target_id), result.up, result.latency_ms, _as_utc(now).timestamp())
        return True


async def run_once(session_factory: sessionmaker[Session], client: httpx.AsyncClient | None,
                   timeout: float, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> int:
    due = await asyncio.to_thread(_load_due, session_factory, now())
    sem = asyncio.Semaphore(config.MAX_CONCURRENT_PROBES)

    async def probe(target_id, url, created_at):
        async with sem:
            try:
                # Explicit injected client for isolated fixtures; production always uses safe DNS-pinned probe.
                result = await (check_url(client, url, timeout) if client is not None else check_public_url(url, timeout))
                return await asyncio.to_thread(_save, session_factory, target_id, url, created_at, result, now())
            except Exception:
                log.exception("probe persistence failed for target %d", target_id)
                return False

    return sum(await asyncio.gather(*(probe(*target) for target in due)))


async def poll_forever(session_factory: sessionmaker[Session], poll_seconds: float, timeout: float) -> None:
    while True:
        try:
            probed = await run_once(session_factory, None, timeout)
            if probed:
                log.info("persisted %d probe(s)", probed)
        except Exception:
            log.exception("poll cycle failed")
        await asyncio.sleep(poll_seconds)
