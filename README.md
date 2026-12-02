# WiFi Access Point Manager

Web application to run and manage a **multi-SSID WiFi access point** in a Proxmox LXC container (or a small VM).
Each WiFi network (SSID) is bridged to one of the wired networks the container is connected to, so WiFi devices land
in the same network as wired devices. DHCP, DNS, routing and firewalling stay with the existing infrastructure.

> **Status:** feature-complete and tested with **simulated hardware only**: mock profiles, Linux kernel radios
> simulated by `mac80211_hwsim` with real hostapd and real WiFi clients, and the installer in Alpine and Debian
> containers. **Not yet verified on a real WiFi card or in a real Proxmox container.** See
> [TEST_REPORT.md](TEST_REPORT.md) and the [first deployment checklist](docs/checklist.md).

## Features

- Several SSIDs per radio (as far as the card allows), each bridged to a chosen network (separate bridge or VLAN)
- WPA2, WPA2/WPA3 and WPA3 per SSID; hidden SSIDs; enable/disable without losing settings
- Radio settings: band, channel (incl. automatic and DFS where supported), channel width, transmit power
- Every setting is validated against what the WiFi card reports; unsupported options are not offered
- Changes are reviewed and applied together; automatic rollback if the WiFi does not come up; configuration history
- Connected clients with signal, connection time and traffic
- Status of radios, services, interfaces and the regulatory domain; audit log
- Encrypted configuration backups; diagnostics report without secrets
- Secure by design: HTTPS, Argon2id, CSRF protection, login lockout, unprivileged web app + minimal root helper
- Simulation mode for development and demos on any OS (Windows included), no hardware needed

## Documentation

| For | Document |
|---|---|
| Proxmox host: preparation, container, WiFi card | [docs/proxmox.md](docs/proxmox.md) |
| Installation, upgrade, removal in the container | [docs/install.md](docs/install.md) |
| WiFi hardware requirements and card recommendations | [docs/hardware.md](docs/hardware.md) |
| Network architecture: host vs. container tasks | [docs/network.md](docs/network.md) |
| Using the web interface | [docs/user-manual.md](docs/user-manual.md) |
| Backup and restore | [docs/install.md#backups](docs/install.md#backups), [docs/user-manual.md#system](docs/user-manual.md#system) |
| Troubleshooting | [docs/troubleshooting.md](docs/troubleshooting.md) |
| Security concept | [docs/security.md](docs/security.md) |
| First real deployment | [docs/checklist.md](docs/checklist.md) |
| Architecture | [docs/architecture.md](docs/architecture.md) |
| Decisions and deviations from the spec | [docs/decisions.md](docs/decisions.md) |
| Phases, risks, open questions | [docs/roadmap.md](docs/roadmap.md) |
| Development, tests, release | [docs/development.md](docs/development.md) |
| Test results and verification levels | [TEST_REPORT.md](TEST_REPORT.md) |
| Original requirements | [spec.md](spec.md) |

## Quick start (on Proxmox)

1. On the host: `bash proxmox/host-check.sh`, then prepare the host ([proxmox.md](docs/proxmox.md)).
2. Create the container and install, e.g.
   `bash proxmox/create-container.sh --wifi wlp3s0 --mgmt vmbr0 --uplink vmbr1 --bundle wap-0.1.0.tar.gz`
3. Open `https://<container-ip>:8443/`, sign in as `admin` with the password from `/root/wap-initial-password`.

Try it without hardware (any OS, simulation mode): see [docs/development.md](docs/development.md).

## Technical dependencies

| Part | Technology |
|---|---|
| Target system | Alpine Linux 3.21+ (OpenRC) or Debian 13 (systemd), x86_64; Proxmox VE 8/9 LXC container or VM |
| System packages | `hostapd`, `iw`, `iproute2`, `python3` (3.12+), `openssl` (installed by `install.sh`); `iw` on the Proxmox host |
| Backend | Python 3.12+, FastAPI, Uvicorn, SQLAlchemy 2 + Alembic (SQLite), Pydantic 2, argon2-cffi, cryptography |
| Privileged helper | Python standard library only |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query (built at release time; no Node.js on the target) |
| Tests | pytest, Vitest + Testing Library, Playwright, mac80211_hwsim + hostapd + wpa_supplicant, Docker (system tests) |
| CI/CD | GitHub Actions: tests on Ubuntu, Alpine, Windows; hwsim integration; installer system tests; release bundle |

## Repository layout

`backend/` (FastAPI app and the root helper `wap.helper`) · `frontend/` (React) · `mock/` (simulated hardware) ·
`deploy/` (installer, services, release build, templates) · `proxmox/` (host scripts) · `tests/` (end-to-end,
hwsim, system tests, report) · `docs/`
