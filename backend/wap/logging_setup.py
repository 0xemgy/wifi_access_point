"""Logging configuration with secret redaction on every handler."""

from __future__ import annotations

import logging
import os

from wap.security.redact import RedactingFilter


def setup_logging() -> None:
    root = logging.getLogger()
    if any(getattr(h, "_wap", False) for h in root.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    handler._wap = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.setLevel(os.environ.get("WAP_LOG_LEVEL", "INFO").upper())
    for h in root.handlers:  # e.g. pytest's capture handler
        if not any(isinstance(f, RedactingFilter) for f in h.filters):
            h.addFilter(RedactingFilter())
