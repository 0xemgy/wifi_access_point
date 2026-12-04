"""`wap-web` entry point: runs the web application with uvicorn."""

from __future__ import annotations

import errno
import logging
import socket

import uvicorn

from wap.main import create_app
from wap.settings import load_settings

log = logging.getLogger("wap")

ALL_ADDRESSES = "::"
# errors that mean "this system has no IPv6", not "the port is taken" (which must stay an error)
NO_IPV6_ERRORS = (errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, errno.EPROTONOSUPPORT)


def listen_socket(host: str, port: int) -> socket.socket:
    """Bound listening socket. `::` means all IPv4 and IPv6 addresses (dual stack); if the system has no IPv6,
    it falls back to all IPv4 addresses (`0.0.0.0`). Other values bind exactly that address."""
    if host == ALL_ADDRESSES:
        try:
            return _bind(socket.AF_INET6, ALL_ADDRESSES, port, dual_stack=True)
        except OSError as exc:
            if exc.errno not in NO_IPV6_ERRORS:
                raise
            log.warning("IPv6 is not available (%s); listening on IPv4 only", exc.strerror or exc)
            host = "0.0.0.0"  # all IPv4 addresses is the point of this setting  # noqa: S104  # nosec B104
    return _bind(socket.AF_INET6 if ":" in host else socket.AF_INET, host, port, dual_stack=False)


def _bind(family: socket.AddressFamily, host: str, port: int, dual_stack: bool) -> socket.socket:
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        if dual_stack:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    sock.set_inheritable(True)
    return sock


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    if settings.is_mock:
        log.warning(
            "Running in MOCK MODE: simulated hardware, no system changes. Open http%s://%s:%s/",
            "s" if settings.tls_cert else "",
            settings.host,
            settings.port,
        )
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        ssl_certfile=str(settings.tls_cert) if settings.tls_cert else None,
        ssl_keyfile=str(settings.tls_key) if settings.tls_key else None,
        server_header=False,
        date_header=False,
        proxy_headers=False,
        log_config=None,
        workers=1,  # apply state and rate limits live in this process
    )
    uvicorn.Server(config).run(sockets=[listen_socket(settings.host, settings.port)])


if __name__ == "__main__":
    main()
