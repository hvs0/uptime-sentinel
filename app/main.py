"""HTTP API, dashboard and metrics endpoint. Starts the background poller on startup."""
import asyncio
from datetime import datetime, timezone
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, HTTPException, Query, Response, status
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import config
from .db import Base, SessionLocal, engine
from .models import Check, Target
from .poller import poll_forever
from .static_path import STATIC_DIR

SUMMARY_WINDOW = 100  # number of recent checks used for the uptime percentage


def _iso_utc(value: datetime) -> str:
    """Serialise a timestamp as explicit UTC. SQLite drops the timezone, so add it back."""
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.isoformat()


class TargetCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    url: HttpUrl
    interval_seconds: int = Field(default=60, ge=10, le=86400)


class TargetOut(BaseModel):
    id: int
    name: str
    url: str
    interval_seconds: int


class CheckOut(BaseModel):
    checked_at: str
    up: bool
    status_code: int | None
    latency_ms: float
    error: str | None


class SummaryOut(BaseModel):
    id: int
    name: str
    url: str
    last_checked_at: str | None
    up: bool | None
    latency_ms: float | None
    uptime_percent: float | None


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # create_all is fine for this project. Production schema changes should use migrations.
    Base.metadata.create_all(bind=engine)
    poller_task = None
    if not config.POLLER_DISABLED:
        poller_task = asyncio.create_task(
            poll_forever(SessionLocal, config.POLL_SECONDS, config.CHECK_TIMEOUT_SECONDS)
        )
    yield
    if poller_task is not None:
        poller_task.cancel()
        with suppress(asyncio.CancelledError):
            await poller_task


app = FastAPI(title="Uptime Sentinel", version="0.1.0", lifespan=lifespan)


@app.get("/api/health", tags=["ops"])
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics", tags=["ops"])
def metrics_endpoint() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/api/targets", response_model=list[TargetOut], tags=["targets"])
def list_targets() -> list[TargetOut]:
    with SessionLocal() as db:
        rows = db.scalars(select(Target).order_by(Target.id)).all()
        return [TargetOut(id=r.id, name=r.name, url=r.url, interval_seconds=r.interval_seconds) for r in rows]


@app.post("/api/targets", response_model=TargetOut, status_code=status.HTTP_201_CREATED, tags=["targets"])
def create_target(payload: TargetCreate) -> TargetOut:
    with SessionLocal() as db:
        target = Target(name=payload.name, url=str(payload.url), interval_seconds=payload.interval_seconds)
        db.add(target)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "a target with this URL already exists")
        db.refresh(target)
        return TargetOut(id=target.id, name=target.name, url=target.url, interval_seconds=target.interval_seconds)


@app.delete("/api/targets/{target_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["targets"])
def delete_target(target_id: int) -> Response:
    with SessionLocal() as db:
        target = db.get(Target, target_id)
        if target is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "target not found")
        db.delete(target)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@app.get("/api/targets/{target_id}/checks", response_model=list[CheckOut], tags=["targets"])
def list_checks(target_id: int, limit: int = Query(default=50, ge=1, le=500)) -> list[CheckOut]:
    with SessionLocal() as db:
        if db.get(Target, target_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "target not found")
        rows = db.scalars(
            select(Check).where(Check.target_id == target_id).order_by(Check.id.desc()).limit(limit)
        ).all()
        return [
            CheckOut(
                checked_at=_iso_utc(r.checked_at),
                up=r.up,
                status_code=r.status_code,
                latency_ms=r.latency_ms,
                error=r.error,
            )
            for r in rows
        ]


@app.get("/api/summary", response_model=list[SummaryOut], tags=["targets"])
def summary() -> list[SummaryOut]:
    """Latest status and uptime over the last SUMMARY_WINDOW checks, for every target."""
    with SessionLocal() as db:
        targets = db.scalars(select(Target).order_by(Target.id)).all()
        out: list[SummaryOut] = []
        for target in targets:
            recent = db.scalars(
                select(Check).where(Check.target_id == target.id).order_by(Check.id.desc()).limit(SUMMARY_WINDOW)
            ).all()
            latest = recent[0] if recent else None
            uptime = (sum(1 for c in recent if c.up) / len(recent) * 100.0) if recent else None
            out.append(
                SummaryOut(
                    id=target.id,
                    name=target.name,
                    url=target.url,
                    last_checked_at=_iso_utc(latest.checked_at) if latest else None,
                    up=latest.up if latest else None,
                    latency_ms=latest.latency_ms if latest else None,
                    uptime_percent=round(uptime, 2) if uptime is not None else None,
                )
            )
        return out


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
