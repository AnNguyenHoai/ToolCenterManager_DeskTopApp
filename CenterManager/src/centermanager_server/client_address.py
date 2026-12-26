"""Whose request this is: the one place that reads the caller's network address.

The sign-in limits count attempts by this address, and a session keeps it. Behind a
proxy every connection comes from the proxy, so then a header names the caller. Anyone
can send that header, so it counts only on a connection from a proxy we trust.
"""

from __future__ import annotations

from ipaddress import IPv4Address, IPv6Address, ip_address

from fastapi import Request

from centermanager_server.settings import Settings


def client_address(request: Request, settings: Settings) -> str:
    """The address of the caller, or of the direct connection if a header is in doubt."""
    direct = request.client.host if request.client is not None else "unknown"
    if not settings.client_ip_header:
        return direct
    peer = _address(direct)
    if peer is None or not any(peer in network for network in settings.proxy_networks()):
        return direct
    values = request.headers.getlist(settings.client_ip_header)
    # A list of addresses is no address either: its first entries can be invented.
    named = _address(values[0].strip()) if len(values) == 1 else None
    return direct if named is None else str(named)


def _address(value: str) -> IPv4Address | IPv6Address | None:
    try:
        address = ip_address(value)
    except ValueError:
        return None
    if isinstance(address, IPv6Address):
        if address.scope_id is not None:
            return None
        # One person has one address, also when a socket shows IPv4 as IPv6.
        return address.ipv4_mapped or address
    return address


__all__ = ["client_address"]
