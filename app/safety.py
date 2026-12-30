"""Owner-authorized management and DNS-pinned public-only probe safety."""
import asyncio
import hmac
import ipaddress
import socket
from urllib.parse import urlsplit

import httpx
from fastapi import Header, HTTPException

from . import config

class UnsafeTarget(ValueError):
    pass

def validate_url(url: str) -> httpx.URL:
    try:
        parsed = urlsplit(url)
        address = httpx.URL(url)
        if (parsed.scheme not in {"http", "https"} or not address.host
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment
                or address.port not in (None, 80 if parsed.scheme == "http" else 443)):
            raise UnsafeTarget("Use a public HTTP(S) URL on its default port, without credentials, query or fragment.")
        if address.host.lower().rstrip(".") in {"localhost", "localhost.localdomain"}:
            raise UnsafeTarget("Private targets are not allowed.")
        try:
            ip = ipaddress.ip_address(address.host)
        except ValueError:
            if "." not in address.host or address.host.lower().endswith((".local", ".internal", ".test", ".localhost")):
                raise UnsafeTarget("Use a public DNS hostname.")
        else:
            if not public_ip(ip):
                raise UnsafeTarget("Private or special-use addresses are not allowed.")
        return address
    except (httpx.InvalidURL, ValueError) as exc:
        if isinstance(exc, UnsafeTarget):
            raise
        raise UnsafeTarget("Invalid HTTP(S) URL.") from exc

def public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        return public_ip(ip.ipv4_mapped)
    if isinstance(ip, ipaddress.IPv6Address) and any(ip in ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "2002::/16", "2001::/32")):
        return False
    return bool(ip.is_global and not ip.is_multicast and not ip.is_reserved
                and not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified)

async def resolve_public(host: str, port: int) -> str:
    """Reject every special-use answer; dial a selected numeric IP, never re-resolve the hostname."""
    answers = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(row[4][0]) for row in answers]
    if not ips or any(not public_ip(ip) for ip in ips):
        raise UnsafeTarget("DNS resolved to a private or special-use address.")
    # IPv4 preferred where both are present; no retry to an unvalidated hostname.
    return str(next((ip for ip in ips if ip.version == 4), ips[0]))

def require_owner(authorization: str | None = Header(default=None)) -> None:
    token = config.ADMIN_TOKEN
    if not token or len(token) < 24:
        raise HTTPException(503, "Target management is disabled until the owner configures a token.")
    if not authorization or not hmac.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
        raise HTTPException(401, "Owner token required.", headers={"WWW-Authenticate": "Bearer"})


def require_viewer(authorization: str | None = Header(default=None)) -> None:
    if not config.PUBLIC_READ:
        require_owner(authorization)


def public_display_url(url: str) -> str:
    """Never disclose credentials/query from legacy target records, even in public-view mode."""
    try:
        return str(validate_url(url))
    except UnsafeTarget:
        return "[unsafe legacy URL blocked]"


def require_metrics(authorization: str | None = Header(default=None)) -> None:
    if not config.PUBLIC_METRICS:
        require_owner(authorization)
