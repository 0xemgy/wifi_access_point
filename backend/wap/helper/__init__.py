"""`wap-helper`: the privileged (root) daemon that controls the WiFi hardware.

Security rules for this package (see docs/architecture.md, Q7):
- Python standard library and `wap.core` only (checked by tests/test_helper_imports.py).
- A fixed allowlist of operations (`wap.helper.server.OPERATIONS`); no generic command execution.
- External programs (`ip`, `iw`, `hostapd`) run with fixed argv lists, absolute paths and no shell.
- All input from the web app is decoded strictly (`wap.core.wire`) and re-validated against freshly
  detected hardware capabilities before anything is changed.
- WiFi passphrases are never logged.
"""
