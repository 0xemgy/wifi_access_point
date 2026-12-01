"""The `WifiBackend` interface.

Implementations:
- `MockBackend` (wap.backends.mock): simulated hardware, used for development and tests.
- `LinuxBackend` (wap.backends.linux): talks to the privileged `wap-helper` (phase 4).

The rest of the application (API, services, frontend) only depends on this interface.
"""

from __future__ import annotations

from typing import Literal, Protocol

from wap.core.models import (
    DesiredState,
    InterfaceInfo,
    Neighbor,
    RadioCapabilities,
    RadioRuntime,
    Regulatory,
    ServiceStatus,
    Station,
    SystemInfo,
    UplinkInfo,
)


class BackendError(RuntimeError):
    """The backend could not perform an operation (e.g. helper not reachable)."""


class ApplyError(BackendError):
    """Applying a configuration failed. The backend may be in a partially applied state."""


class WifiBackend(Protocol):
    @property
    def mode(self) -> Literal["mock", "linux"]: ...

    def capabilities(self) -> list[RadioCapabilities]: ...

    def uplinks(self) -> list[UplinkInfo]: ...

    def runtime(self) -> list[RadioRuntime]: ...

    def stations(self) -> list[Station]: ...

    def neighbors(self) -> list[Neighbor]: ...

    def apply(self, desired: DesiredState) -> None:
        """Apply the desired state. Remembers the previously running state for `rollback`.

        Raises ApplyError if the new configuration could not be brought up.
        """

    def rollback(self) -> None:
        """Restore the state that was running before the last `apply`. Raises ApplyError on failure."""

    def interfaces(self) -> list[InterfaceInfo]: ...

    def services(self) -> list[ServiceStatus]: ...

    def system_info(self) -> SystemInfo: ...

    def regulatory(self) -> Regulatory: ...
