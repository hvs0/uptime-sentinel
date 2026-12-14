"""Background poller: finds targets that are due, probes them concurrently, and stores the results."""
import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from . import metrics
from .checker import CheckResult, check_url
from .models import Check, Target

log = logging.getLogger("sentinel.poller")


def _as_utc(value: datetime) -> datetime:
    # SQLite returns naive datetimes. Everything we store is UTC, so treat naive values as UTC.
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _load_due(session_factory: sessionmaker[Session], now: datetime) -> list[tuple[int, str, str, float]]:
    """Return (id, name, url, timeout) for every target whose last check is older than its interval."""
    with session_factory() as db:
        targets = db.scalars(select(Target)).all()
        last_checked = dict(
            db.execute(select(Check.target_id, func.max(Check.checked_at)).group_by(Check.target_id)).all()
        )
        due = []
        for target in targets:
            last = last_checked.get(target.id)
            if last is None or _as_utc(last) + timedelta(seconds=target.interval_seconds) <= now:
                due.append((target.id, target.name, target.url, float(target.interval_seconds)))
        return due


def _save(session_factory: sessionmaker[Session], results: list[tuple[int, str, CheckResult]], now: datetime) -> None:
    with session_factory() as db:
        for target_id, _name, result in results:
            db.add(
                Check(
                    target_id=target_id,
                    checked_at=now,
                    up=result.up,
                    status_code=result.status_code,
                    latency_ms=result.latency_ms,
                    error=result.error,
                )
            )
        db.commit()


async def run_once(
    session_factory: sessionmaker[Session],
    client: httpx.AsyncClient,
    timeout: float,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
) -> int:
    """Run one polling cycle and return how many targets were probed."""
    current = now()
    # Database calls run in a worker thread so they do not block the event loop.
    due = await asyncio.to_thread(_load_due, session_factory, current)
    if not due:
        return 0

    outcomes = await asyncio.gather(*(check_url(client, url, timeout) for _id, _name, url, _t in due))
    results = [(target_id, name, outcome) for (target_id, name, _url, _t), outcome in zip(due, outcomes)]

    for _target_id, name, outcome in results:
        metrics.record(name, outcome.up, outcome.latency_ms)

    await asyncio.to_thread(_save, session_factory, results, current)
    return len(results)


async def poll_forever(
    session_factory: sessionmaker[Session],
    poll_seconds: float,
    timeout: float,
) -> None:
    """Run `run_once` on a fixed schedule until cancelled."""
    async with httpx.AsyncClient(follow_redirects=True) as client:
        while True:
            try:
                probed = await run_once(session_factory, client, timeout)
                if probed:
                    log.info("probed %d target(s)", probed)
            except Exception:  # keep the loop alive; a bad cycle must not stop monitoring
                log.exception("poll cycle failed")
            await asyncio.sleep(poll_seconds)
