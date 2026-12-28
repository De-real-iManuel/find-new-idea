"""SSRF guard for user-supplied URLs."""
import ipaddress
import socket
from urllib.parse import urlsplit

from app.core.config import get_settings
from app.core.errors import UnsafeUrlError


def resolve_host(host: str) -> list[str]:
    try:
        return sorted({ai[4][0] for ai in socket.getaddrinfo(host, None)})
    except socket.gaierror as e:
        raise UnsafeUrlError(f"Cannot resolve host '{host}'") from e


def _is_public(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%")[0])
    if getattr(addr, "ipv4_mapped", None):
        addr = addr.ipv4_mapped
    return addr.is_global


def validate_public_url(url: str) -> str:
    """Return the url if it is http(s) and every resolved address is public."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrlError("Only http and https URLs are allowed")
    if not parts.hostname:
        raise UnsafeUrlError("URL has no host")
    if parts.username or parts.password:
        raise UnsafeUrlError("URLs with embedded credentials are not allowed")
    if get_settings().allow_private_hosts:
        return url
    try:
        ips = [str(ipaddress.ip_address(parts.hostname))]
    except ValueError:
        ips = resolve_host(parts.hostname)
    for ip in ips:
        if not _is_public(ip):
            raise UnsafeUrlError("URL resolves to a non-public address", {"host": parts.hostname})
    return url
