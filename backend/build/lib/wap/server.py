"""`wap-web` entry point: runs the web application with uvicorn."""

from __future__ import annotations

import logging

import uvicorn

from wap.main import create_app
from wap.settings import load_settings


def main() -> None:
    settings = load_settings()
    app = create_app(settings)
    if settings.is_mock:
        logging.getLogger("wap").warning(
            "Running in MOCK MODE: simulated hardware, no system changes. Open http%s://%s:%s/",
            "s" if settings.tls_cert else "",
            settings.host,
            settings.port,
        )
    uvicorn.run(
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


if __name__ == "__main__":
    main()
