from __future__ import annotations

import ipaddress
import os
import socket

import pytest


@pytest.fixture(autouse=True)
def block_external_network_in_ci(monkeypatch):
    """Fail tests that attempt network egress when CI enables the guard."""

    if os.getenv("MLB_BOT_TEST_BLOCK_EXTERNAL_NETWORK") != "1":
        return

    original_connect = socket.socket.connect
    original_getaddrinfo = socket.getaddrinfo

    def guarded_connect(sock, address):
        if isinstance(address, str):
            return original_connect(sock, address)
        host = str(address[0])
        if _is_loopback(host):
            return original_connect(sock, address)
        raise AssertionError(f"Test attempted prohibited network egress to {host}")

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host is None or _is_loopback(str(host)):
            return original_getaddrinfo(host, *args, **kwargs)
        raise AssertionError(f"Test attempted prohibited DNS lookup for {host}")

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False
