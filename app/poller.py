"""Bounded single-process polling. Actual persisted outcomes own the metrics."""
import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from . import config, metrics
from .checker import CheckResult, check_url, check_public_url
from .models import Check, Target, TargetSequence

log = logging.getLogger("sentinel.poller")
mutation_lock = threading.RLock()


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _load_due(session_factory: sessionmaker[Session], now: datetime) -> list[tuple[int, str, datetime]]:
    with session_factory() as db:
        targets = db.scalars(select(Target).order_by(Target.id).limit(config.MAX_TARGETS)).all()
        due = []
        for target in targets:
            # Indexed latest record, not a grouping scan over historical rows.
            last = db.scalar(select(Check.checked_at).where(Check.target_id == target.id).order_by(Check.id.desc()).limit(1))
            if last is None or _as_utc(last) + timedelta(seconds=target.interval_seconds) <= now:
                due.append((target.id, target.url, target.created_at))
        return due


def _prune_target(db: Session, target_id: int) -> None:
    # Latest insertion order is also the API summary/history order. Bound query results and delete
    # only rows older than the 1,000th retained check for this exact target in the same transaction.
    cutoff = db.scalar(select(Check.id).where(Check.target_id == target_id)
                       .order_by(Check.id.desc()).offset(config.HISTORY_LIMIT - 1).limit(1))
    if cutoff is not None:
        db.execute(delete(Check).where(Check.target_id == target_id, Check.id < cutoff))


def initialize_retention(session_factory) -> None:
    """One-time-compatible, idempotent pruning on startup; take a DB backup before upgrading."""
    with mutation_lock, session_factory() as db:
        ids = db.scalars(select(Target.id).order_by(Target.id).limit(config.MAX_TARGETS + 1)).all()
        if len(ids) > config.MAX_TARGETS:
            raise RuntimeError("Legacy database exceeds the target limit. Back it up and reduce targets before starting.")
        # Preserve the highest ever-observed legacy ID BEFORE deleting unattached orphan records.
        highest = max(db.scalar(select(func.max(Target.id))) or 0, db.scalar(select(func.max(Check.target_id))) or 0)
        sequence = db.get(TargetSequence, 1)
        if sequence:
            sequence.next_id = max(sequence.next_id, highest + 1)
        else:
            db.add(TargetSequence(id=1, next_id=highest + 1))
        # Legacy orphan records already had no target. No target is deleted by the migration.
        db.execute(delete(Check).where(Check.target_id.not_in(select(Target.id))))
        for target_id in ids:
            _prune_target(db, target_id)
        db.commit()


def _save(session_factory, target_id, url, created_at, result, now) -> bool:
    # Recheck identity under the same lock as deletion; discard a late result for a removed/replaced target.
    with mutation_lock, session_factory() as db:
        target = db.get(Target, target_id)
        if not target or target.url != url or target.created_at != created_at:
            return False
        db.add(Check(target_id=target_id, checked_at=now, up=result.up,
                     status_code=result.status_code, latency_ms=result.latency_ms, error=result.error))
        db.flush()
        _prune_target(db, target_id)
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
