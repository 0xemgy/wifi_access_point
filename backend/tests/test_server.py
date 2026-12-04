"""Listening socket of wap-web: dual stack with IPv4 fallback."""

from __future__ import annotations

import errno
import socket

import pytest

from wap import server


def _connects(family: socket.AddressFamily, host: str, port: int) -> bool:
    with socket.socket(family, socket.SOCK_STREAM) as c:
        c.settimeout(2)
        return c.connect_ex((host, port)) == 0


@pytest.mark.skipif(not socket.has_ipv6, reason="no IPv6 on this machine")
def test_all_addresses_accepts_ipv4_and_ipv6() -> None:
    sock = server.listen_socket("::", 0)
    try:
        port = sock.getsockname()[1]
        assert sock.family == socket.AF_INET6
        assert _connects(socket.AF_INET, "127.0.0.1", port)
        assert _connects(socket.AF_INET6, "::1", port)
    finally:
        sock.close()


def test_falls_back_to_ipv4_without_ipv6(monkeypatch: pytest.MonkeyPatch) -> None:
    real_bind = server._bind

    def no_ipv6(family: socket.AddressFamily, host: str, port: int, dual_stack: bool) -> socket.socket:
        if family == socket.AF_INET6:
            raise OSError(errno.EAFNOSUPPORT, "Address family not supported by protocol")
        return real_bind(family, host, port, dual_stack)

    monkeypatch.setattr(server, "_bind", no_ipv6)
    sock = server.listen_socket("::", 0)
    try:
        assert sock.family == socket.AF_INET
        assert sock.getsockname()[0] == "0.0.0.0"  # noqa: S104
    finally:
        sock.close()


def test_port_in_use_is_not_hidden_by_the_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    def busy(*_args: object, **_kwargs: object) -> socket.socket:
        raise OSError(errno.EADDRINUSE, "Address already in use")

    monkeypatch.setattr(server, "_bind", busy)
    with pytest.raises(OSError) as info:
        server.listen_socket("::", 8443)
    assert info.value.errno == errno.EADDRINUSE


def test_specific_address() -> None:
    sock = server.listen_socket("127.0.0.1", 0)
    try:
        assert sock.family == socket.AF_INET
        assert _connects(socket.AF_INET, "127.0.0.1", sock.getsockname()[1])
    finally:
        sock.close()
