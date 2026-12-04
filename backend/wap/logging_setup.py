"""Logging configuration with secret redaction on every handler."""

from __future__ import annotations

import logging
import os
import sys

from wap.security.redact import RedactingFilter


def setup_logging() -> None:
    root = logging.getLogger()
    if any(getattr(h, "_wap", False) for h in root.handlers):
        return
    # Below WARNING to stdout, the rest to stderr: the OpenRC service logs stdout as daemon.info and
    # stderr as daemon.err, so normal messages must not end up as errors in /var/log/messages.
    out = logging.StreamHandler(sys.stdout)
    out.addFilter(lambda record: record.levelno < logging.WARNING)
    err = logging.StreamHandler(sys.stderr)
    err.setLevel(logging.WARNING)
    for handler in (out, err):
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        handler.addFilter(RedactingFilter())
        handler._wap = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel(os.environ.get("WAP_LOG_LEVEL", "INFO").upper())
    for h in root.handlers:  # e.g. pytest's capture handler
        if not any(isinstance(f, RedactingFilter) for f in h.filters):
            h.addFilter(RedactingFilter())
