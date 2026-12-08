# AGENTS.md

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
- Never rename the WiFi card's interface in the container: after a container stop the card returns to the host under
  its in-container name, and `lxc.net.N.link` must still match ([ADR-007](docs/decisions.md)).
- Real-deployment feedback is dropped into `feedback_commissioning/` (gitignored). It contains client MACs, hostnames,
  IP addresses and SSIDs: never commit it, and never copy such identifiers into docs, tests or commit messages.

## Layout
- `backend/` FastAPI app (`wap` package) incl. `wap.helper` (privileged daemon)
- `frontend/` React + TypeScript + Tailwind (Vite)
- `mock/` simulated hardware profiles (YAML)
- `tests/` cross-cutting tests (e2e, hwsim integration, install scripts); unit tests live next to their code
- `deploy/` install scripts, OpenRC/systemd units, templates
- `proxmox/` host-side helper scripts and LXC config examples
- `docs/` documentation

## Commands
In `backend/` (setup, Linux and release: [docs/development.md](docs/development.md)):

```powershell
.\.venv\Scripts\wap-web                # app in mock mode, http://127.0.0.1:8443 (admin / admin)
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\ruff check wap tests ..\tests\integration
.\.venv\Scripts\mypy wap
.\.venv\Scripts\bandit -q -r wap
```

CI also runs `ruff format --check wap tests ../tests/integration ../tests/install ../tests/make_test_report.py`.

In `frontend/`: `npm test`, `npm run lint`, `npm run typecheck`, `npm run build`. Run Vitest from a path with an
upper-case drive letter (`Set-Location C:\work\...`); with `c:\` every suite fails with "failed to find the current
suite". E2E in `tests/e2e/` (after the frontend build): set `E2E_PYTHON` to the absolute Windows path of the venv's
`python.exe`, then `npx playwright test`.

## Documents
[spec.md](spec.md) requirements · [docs/architecture.md](docs/architecture.md) ·
[docs/decisions.md](docs/decisions.md) ADRs, deviations · [docs/roadmap.md](docs/roadmap.md) phases, risks, open
questions · [docs/hardware.md](docs/hardware.md) cards · [docs/development.md](docs/development.md) development, tests,
release · [docs/checklist.md](docs/checklist.md) first deployment · [docs/security.md](docs/security.md)

Deviations from the documentation standard (user's decision, 2026-12-02): `docs/checklist.md` keeps its name because it
is written for the colleague who does the first deployment; `docs/development.md` stays one document.
