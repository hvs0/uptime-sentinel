"""Tests for the probe logic, using httpx's mock transport so no network is needed."""
import httpx
import pytest

from app.checker import check_url


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.asyncio
async def test_2xx_is_up() -> None:
    async with _client(lambda request: httpx.Response(200)) as client:
        result = await check_url(client, "https://svc.test/health", timeout=2)
    assert result.up is True
    assert result.status_code == 200
    assert result.error is None
    assert result.latency_ms >= 0


@pytest.mark.asyncio
async def test_5xx_is_down_with_error_text() -> None:
    async with _client(lambda request: httpx.Response(503)) as client:
        result = await check_url(client, "https://svc.test/health", timeout=2)
    assert result.up is False
    assert result.status_code == 503
    assert result.error == "HTTP 503"


@pytest.mark.asyncio
async def test_network_error_is_down_not_a_crash() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with _client(handler) as client:
        result = await check_url(client, "https://svc.test/health", timeout=2)
    assert result.up is False
    assert result.status_code is None
    assert result.error == "ConnectError"
