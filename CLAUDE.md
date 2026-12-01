# CLAUDE.md

Web app to manage a Linux multi-SSID WiFi **access point** (not a router) running in a Proxmox LXC container
(VM with PCIe passthrough as fallback). Requirements: [spec.md](spec.md). Architecture: [docs/architecture.md](docs/architecture.md).

## Ground rules
- Development happens on Windows without WiFi hardware or Linux. Everything must run in **mock mode** locally;
  Linux-only code is exercised in GitHub Actions (Alpine/Debian containers, `mac80211_hwsim`).
- Never claim something is hardware-verified unless it was tested on real hardware. Mock and hwsim results are
  labelled as such in test reports and docs.
- Band, channel, TX power belong to a **radio**, not to an SSID. Validate every config against the radio's reported
  capabilities (interface combinations, channel flags) before applying.
- Out of scope: DHCP, DNS, routing, NAT, firewall. The app never edits Proxmox host configuration.
- `wap-web` runs unprivileged. Only `wap-helper` runs as root; it is stdlib-only, accepts a fixed allowlist of
  operations, re-validates input, never uses a shell.
- WiFi passphrases and admin passwords never appear in logs, API responses, or audit entries.

## Layout
- `backend/` FastAPI app (`wap` package) incl. `wap.helper` (privileged daemon)
- `frontend/` React + TypeScript + Tailwind (Vite)
- `mock/` simulated hardware profiles (YAML)
- `tests/` cross-cutting tests (e2e, hwsim integration, install scripts); unit tests live next to their code
- `deploy/` install scripts, OpenRC/systemd units, templates
- `proxmox/` host-side helper scripts and LXC config examples
- `docs/` documentation
