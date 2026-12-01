"""WiFi backends: the boundary between the application and the (real or simulated) hardware."""

from .base import ApplyError, BackendError, WifiBackend

__all__ = ["ApplyError", "BackendError", "WifiBackend"]
