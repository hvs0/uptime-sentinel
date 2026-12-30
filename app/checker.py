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
    """GET the URL. Only direct HTTP 2xx counts as up. Network errors count as down, not as crashes."""
    started = time.perf_counter()
    try:
        response = await client.get(url, timeout=timeout)
    except httpx.HTTPError as exc:
        # Timeouts, DNS failures and refused connections all land here.
        return CheckResult(False, None, _elapsed_ms(started), type(exc).__name__)

    up = 200 <= response.status_code < 300
    error = None if up else f"HTTP {response.status_code}"
    return CheckResult(up, response.status_code, _elapsed_ms(started), error)


def _elapsed_ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000.0


async def check_public_url(url: str, timeout: float) -> CheckResult:
    """Bounded header-only observation. No proxy, redirects, cookies, or DNS re-resolution."""
    import asyncio
    import socket
    from .safety import UnsafeTarget, resolve_public, validate_url

    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout):
            target = validate_url(url)
            address = await resolve_public(target.host, target.port or (443 if target.scheme == "https" else 80))
            # Separate client per probe: never reuse TLS connections between virtual hosts on an IP.
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as client:
                async with client.stream("GET", target.copy_with(host=address), timeout=timeout,
                                         headers={"Host": target.netloc.decode("ascii")},
                                         extensions={"sni_hostname": target.host}) as response:
                    code = response.status_code
                    # Redirects deliberately aren't followed; only direct HTTP 2xx is healthy.
                    return CheckResult(200 <= code < 300, code, _elapsed_ms(started),
                                       None if 200 <= code < 300 else f"HTTP {code}")
    except UnsafeTarget:
        return CheckResult(False, None, _elapsed_ms(started), "UnsafeTargetBlocked")
    except (httpx.HTTPError, TimeoutError, socket.gaierror) as exc:
        return CheckResult(False, None, _elapsed_ms(started), type(exc).__name__)
