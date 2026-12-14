"""Probe a URL once and describe the outcome. Pure I/O, with no database access."""
import time
from dataclasses import dataclass

import httpx


@dataclass(frozen=True)
class CheckResult:
    up: bool
    status_code: int | None
    latency_ms: float
    error: str | None


async def check_url(client: httpx.AsyncClient, url: str, timeout: float) -> CheckResult:
    """GET the URL. Any status below 400 counts as up. Network errors count as down, not as crashes."""
    started = time.perf_counter()
    try:
        response = await client.get(url, timeout=timeout)
    except httpx.HTTPError as exc:
        # Timeouts, DNS failures and refused connections all land here.
        return CheckResult(False, None, _elapsed_ms(started), type(exc).__name__)

    up = response.status_code < 400
    error = None if up else f"HTTP {response.status_code}"
    return CheckResult(up, response.status_code, _elapsed_ms(started), error)


def _elapsed_ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000.0
