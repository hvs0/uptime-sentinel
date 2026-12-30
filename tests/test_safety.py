"""Safe synthetic DNS/HTTP boundary tests; never access any real target."""
import socket
import asyncio
import httpx
import pytest
from app import safety
from app.checker import check_public_url


@pytest.mark.asyncio
async def test_mixed_private_dns_answer_rejected(monkeypatch):
    async def resolve(*_args, **_kwargs):
        return [(socket.AF_INET,0,0,"",("93.184.216.34",443)),
                (socket.AF_INET,0,0,"",("127.0.0.1",443))]
    monkeypatch.setattr(asyncio.get_running_loop(),"getaddrinfo",resolve)
    with pytest.raises(safety.UnsafeTarget):
        await safety.resolve_public("example.com",443)
    assert (await check_public_url("https://example.com/",1)).error=="UnsafeTargetBlocked"


@pytest.mark.asyncio
async def test_pinned_ip_tls_sni_and_no_redirect_or_body(monkeypatch):
    requests=[]
    async def resolve(host,port):
        assert (host,port)==("example.com",443)
        return "93.184.216.34"
    monkeypatch.setattr(safety,"resolve_public",resolve)
    actual=httpx.AsyncClient
    def handler(request):
        requests.append(request)
        return httpx.Response(302,headers={"Location":"http://127.0.0.1/"})
    def client(**kwargs):
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return actual(transport=httpx.MockTransport(handler),**kwargs)
    monkeypatch.setattr(httpx,"AsyncClient",client)
    result=await check_public_url("https://example.com/health",1)
    assert not result.up and result.status_code==302
    assert len(requests)==1
    assert requests[0].url.host=="93.184.216.34"
    assert requests[0].headers["host"]=="example.com"
    assert requests[0].extensions["sni_hostname"]=="example.com"


@pytest.mark.asyncio
async def test_dns_timeout_is_recorded(monkeypatch):
    async def resolve(*_):
        await asyncio.sleep(10)
    monkeypatch.setattr(safety,"resolve_public",resolve)
    result=await check_public_url("https://example.com/",0.01)
    assert not result.up and result.error=="TimeoutError"


@pytest.mark.parametrize("value",["64:ff9b::7f00:1","2002:7f00:1::","2001::1","ff02::1"])
def test_transition_and_multicast_addresses_are_not_public(value):
    import ipaddress
    assert not safety.public_ip(ipaddress.ip_address(value))


@pytest.mark.parametrize("url",["http://[broken","https://example.com:invalid/","http://[::1","https://example.com＠bad.example/"])
@pytest.mark.asyncio
async def test_malformed_legacy_urls_are_blocked_without_dns(url, monkeypatch):
    async def forbidden(*_):
        pytest.fail("Malformed legacy URL must not resolve DNS.")
    monkeypatch.setattr(safety,"resolve_public",forbidden)
    assert safety.public_display_url(url)=="[unsafe legacy URL blocked]"
    result=await check_public_url(url,1)
    assert not result.up and result.error=="UnsafeTargetBlocked"


@pytest.mark.parametrize("value",["0","-1","nan","inf","-inf","301","oops"])
def test_invalid_poll_env_fails_closed(value,monkeypatch):
    from app import config
    monkeypatch.setenv("SENTINEL_POLL_SECONDS",value)
    with pytest.raises(ValueError):
        config._bounded_seconds("SENTINEL_POLL_SECONDS","15",1,300)


@pytest.mark.parametrize("value",["0","-0.1","nan","inf","61","oops"])
def test_invalid_timeout_env_fails_closed(value,monkeypatch):
    from app import config
    monkeypatch.setenv("SENTINEL_CHECK_TIMEOUT_SECONDS",value)
    with pytest.raises(ValueError):
        config._bounded_seconds("SENTINEL_CHECK_TIMEOUT_SECONDS","5",0.1,60)
