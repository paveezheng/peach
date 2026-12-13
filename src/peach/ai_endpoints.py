"""Validate user-configured AI bases and pin the destination before sending credentials."""
from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlsplit

from .http import FAKE_IP, FAKE_IP_V6, LOCAL_NAME_SUFFIXES, host_addresses

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_SINGLE_LABEL = re.compile(_LABEL, re.ASCII)
_HEX_LITERAL = re.compile(r"0x[0-9a-f]+", re.ASCII)
_DOMAIN = re.compile(rf"(?:{_LABEL}\.)+{_LABEL}", re.ASCII)
_PATH = re.compile(r"(?:/[A-Za-z0-9_~.\-]+)*/?", re.ASCII)
_LAN_V4 = (
    ipaddress.IPv4Network((bytes((10, 0, 0, 0)), 8)),
    ipaddress.IPv4Network((bytes((172, 16, 0, 0)), 12)),
    ipaddress.IPv4Network((bytes((192, 168, 0, 0)), 16)),
)
_LAN_V6 = ipaddress.IPv6Network("fc00::/7")


def _is_ipv4_mapped(ip) -> bool:
    return isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None


def _is_fake_ip(ip) -> bool:
    if isinstance(ip, ipaddress.IPv4Address):
        return ip in FAKE_IP
    return isinstance(ip, ipaddress.IPv6Address) and ip in FAKE_IP_V6


def is_private_lan(ip):
    if _is_ipv4_mapped(ip):
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address):
        return ip in _LAN_V6
    return any(ip in network for network in _LAN_V4)


def is_local_target(address: str) -> bool:
    try:
        ip = _unwrap_ip(address)
    except ValueError:
        return False
    return not _is_fake_ip(ip) and (ip.is_loopback or is_private_lan(ip))


def _public(ip):
    return ip.is_global and not (ip.is_multicast or ip.is_reserved)


def _unwrap_ip(address: str):
    ip = ipaddress.ip_address(address)
    return ip.ipv4_mapped if _is_ipv4_mapped(ip) else ip


def _is_inet_aton(host: str) -> bool:
    try:
        socket.inet_aton(host)
    except (OSError, ValueError):
        return False
    return True


def _is_local_name(host: str) -> bool:
    if host == "localhost":
        return True
    if "." not in host:
        return (
            bool(_SINGLE_LABEL.fullmatch(host))
            and not host.isdigit()
            and not _HEX_LITERAL.fullmatch(host)
            and not _is_inet_aton(host)
        )
    if len(host) > 253 or not _DOMAIN.fullmatch(host):
        return False
    return any(host == suffix or host.endswith("." + suffix) for suffix in LOCAL_NAME_SUFFIXES)


def _is_domain(host: str) -> bool:
    return (
        len(host) <= 253
        and bool(_DOMAIN.fullmatch(host))
        and host.rsplit(".", 1)[-1][0].isalpha()
        and not _is_inet_aton(host)
    )


def _port_override(fallback, raw):
    if not raw:
        return fallback
    if not re.fullmatch(r"[0-9]{1,5}", raw) or not 1 <= int(raw) <= 65535:
        raise ValueError("invalid API port")
    return int(raw)


def normalize_base(raw: str, custom_port: str = "") -> str:
    """Return the canonical protocol base, including any non-default port."""
    if (len(raw) > 512 or any(not 33 <= ord(char) < 127 for char in raw)
            or any(char in raw for char in "\\?#@%")):
        raise ValueError("invalid API base")
    parsed = urlsplit(raw)
    host = parsed.hostname or ""
    port = _port_override(parsed.port, custom_port)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if _is_ipv4_mapped(ip):
        raise ValueError("invalid API address")
    loopback = host == "localhost" or (ip is not None and ip.is_loopback)
    private_lan = ip is not None and not _is_fake_ip(ip) and is_private_lan(ip)
    local_name = ip is None and _is_local_name(host)
    if (parsed.scheme not in ("http", "https")
            or (parsed.scheme == "http" and not (loopback or private_lan or local_name))
            or port == 0 or not _PATH.fullmatch(parsed.path)
            or any(segment in (".", "..") for segment in parsed.path.split("/"))):
        raise ValueError("invalid API base")
    if ip is not None:
        if _is_fake_ip(ip) or not (loopback or _public(ip) or private_lan):
            raise ValueError("invalid API address")
        host = f"[{ip.compressed}]" if ip.version == 6 else ip.compressed
    elif not local_name and not _is_domain(host):
        raise ValueError("invalid API host")
    authority = host if port in (None, 80 if parsed.scheme == "http" else 443) else f"{host}:{port}"
    return f"{parsed.scheme}://{authority}{parsed.path.rstrip('/')}"


def pinned_target(endpoint: str) -> tuple[str, str, int]:
    parsed = urlsplit(endpoint)
    host = parsed.hostname
    if not host or parsed.scheme not in ("http", "https"):
        raise ValueError("invalid API base")
    port = parsed.port
    if port == 0:
        raise ValueError("invalid API port")
    port = (80 if parsed.scheme == "http" else 443) if port is None else port
    if host == "localhost":
        return host, "127.0.0.1", port
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        local_name = _is_local_name(host)
        if not local_name and (parsed.scheme != "https" or not _is_domain(host)):
            raise ValueError("invalid API host")
        addresses = host_addresses(host)
        if not addresses:
            raise ValueError("API host did not resolve")
        try:
            resolved = [_unwrap_ip(address) for address in addresses]
        except ValueError:
            raise ValueError("API host resolved to invalid address") from None
        if local_name:
            if not all((item.is_loopback or is_private_lan(item)) and not _is_fake_ip(item) for item in resolved):
                raise ValueError("local API host must resolve to loopback or private LAN addresses")
            return host, str(resolved[0]), port
        if all(_is_fake_ip(item) for item in resolved):
            # Prefer IPv4 Fake-IP over IPv6 (RFC 6724 may sort fc00::/18 first).
            preferred = next((item for item in resolved if isinstance(item, ipaddress.IPv4Address)), resolved[0])
            return host, str(preferred), port
        if not (
            all(_public(item) for item in resolved)
            or all(is_private_lan(item) and not _is_fake_ip(item) for item in resolved)
        ):
            raise ValueError("API host must resolve to public, private LAN, or Fake-IP addresses")
        return host, str(resolved[0]), port
    if _is_ipv4_mapped(ip) or _is_fake_ip(ip) or not (
        ip.is_loopback or is_private_lan(ip) or (parsed.scheme == "https" and _public(ip))
    ):
        raise ValueError("invalid API address")
    return host, str(ip), port
