# Security concept

Summary for administrators. Design details: [architecture.md §7](architecture.md#7-security-concept).

## What is protected, and how

| Area | Measure |
|---|---|
| Access to the web interface | HTTPS only (self-signed certificate, replaceable); login required for everything except a health check; reachable only from the management network because the container has no address in the other networks |
| Admin password | Argon2id hash; random initial password, change forced at first login; at least 10 characters |
| Brute force | lockout for 15 minutes after 5 failed attempts per user (15 per IP address) |
| Sessions | random token, only its hash stored; cookie `HttpOnly`, `Secure`, `SameSite=Strict`; logout after 30 minutes idle and after 12 hours at the latest; sessions can be listed and ended |
| Cross-site attacks | CSRF token on every change, `Origin` check, strict Content Security Policy, no framing |
| WiFi passwords | never returned by the API or shown again, never written to logs, the audit log or diagnostics; stored encrypted in the database (key file `/var/lib/wap/secret.key`, readable only by user `wap`) |
| Privilege separation | the web application runs as unprivileged user `wap`. Only `wap-helper` runs as root: it accepts a fixed list of operations from the `wap` user only, checks every input again against the hardware, and starts only `ip`, `iw` and `hostapd` (no shell). Even a compromised web application cannot run arbitrary commands as root or inject hostapd settings. |
| Configuration injection | SSIDs are written hex-encoded, passwords are restricted to printable characters, interface names to a strict pattern |
| Backups | exported backups are encrypted with a password you choose (scrypt + AES-GCM) |
| Traceability | audit log of logins and all changes (without secret values) |
| Supply chain | dependency audits (pip-audit, npm audit) and static security checks (bandit, shellcheck) in every CI run |

## Honest limitations

- **WiFi passwords on the system:** hostapd needs them in plain text. The generated configuration files
  `/run/wap/conf/*.conf` (memory only, mode 0600, root) and the helper's state file `/run/wap/state.json` contain
  them. Anyone with root access to the container can read them.
- **Root in the container** can read the database key and therefore the stored WiFi passwords. Protect access to the
  container and to the Proxmox host accordingly.
- **Privileged container:** root in a privileged container is root on the Proxmox host's kernel, so a compromised
  helper endangers the host. An unprivileged container limits this.
- **Self-signed certificate:** browsers warn until you install your own certificate (`tls_cert`/`tls_key` in
  `/etc/wap/wap.toml`).
- **SSIDs on the management network:** devices on such an SSID can reach the web interface login page. The interface
  warns about this; prefer a separate management network.
- **One admin account** (multi-user roles are not part of this version).
- **Firewall off on the container NICs** is required for bridging (see [network.md](network.md)). Traffic filtering
  between networks belongs on your router/firewall.

## Recommendations

1. Change the initial password at once, delete `/root/wap-initial-password`.
2. Keep the management network separate from WiFi networks for guests and IoT devices.
3. Use *WPA2/WPA3* or *WPA3* where all devices support it; use long WiFi passwords.
4. Keep the container updated (`apk upgrade` / `apt upgrade`) and install new releases of this application.
5. Keep exported backups and their passwords safe: they contain all WiFi passwords.
