"""Linux backend (talks to the privileged wap-helper). Implemented in phase 4."""

from __future__ import annotations

from typing import Literal

from wap.backends.base import BackendError
from wap.settings import Settings


class LinuxBackend:
    mode: Literal["linux"] = "linux"

    def __init__(self, settings: Settings) -> None:
        raise BackendError(
            "The Linux backend is not implemented yet (planned for phase 4). Use WAP_MODE=mock."
        )
