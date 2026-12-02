# Development guide

Everything runs on Windows (or any OS) in **mock mode**: simulated radios, uplinks and clients, no system changes.

## Backend

Requirements: Python 3.12+.

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"     # Linux/macOS: .venv/bin/...

# run the API in mock mode on http://127.0.0.1:8443 (login: admin / admin)
.\.venv\Scripts\wap-web
# API documentation (mock mode only): http://127.0.0.1:8443/api/docs
```

Useful environment variables (all settings: [backend/wap/settings.py](../backend/wap/settings.py)):

| Variable | Meaning | Default |
|---|---|---|
| `WAP_MODE` | `mock` or `linux` | `mock` |
| `WAP_DATA_DIR` | database, secret key | `./var` |
| `WAP_MOCK_PROFILE` | simulated hardware profile | `mock/default.yaml` |
| `WAP_PORT` / `WAP_HOST` | listen address | `8443` / `127.0.0.1` |
| `WAP_CONFIG` | TOML config file | `/etc/wap/wap.toml` |

Simulated hardware profiles live in [mock/](../mock/). In mock mode, faults can be injected via
`PUT /api/v1/mock/faults` (e.g. `{"fail_apply_count": 1}`) to try out rollback.

### Checks

```powershell
.\.venv\Scripts\pytest                 # tests: mock hardware + helper on a simulated Linux system
.\.venv\Scripts\ruff check wap tests ..\tests\integration   # lint
.\.venv\Scripts\ruff format wap tests ..\tests\integration  # format
.\.venv\Scripts\mypy wap               # types
.\.venv\Scripts\bandit -q -r wap       # security lint
```

### Database migrations

Schema changes need an Alembic migration:

```powershell
.\.venv\Scripts\alembic -c wap/migrations/alembic.ini revision --autogenerate -m "describe change"
```

## Frontend

Requirements: Node.js 22+.

```powershell
cd frontend
npm install
npm run dev          # http://localhost:5173, proxies /api to the backend on 127.0.0.1:8443
```

Start the backend (`wap-web`, see above) in a second terminal first. For a production-like setup run
`npm run build`; the backend then serves `frontend/dist` itself on http://127.0.0.1:8443/.

| Command | Purpose |
|---|---|
| `npm test` | unit and component tests (Vitest, fake API) |
| `npm run lint` / `npm run typecheck` | ESLint / TypeScript |
| `npm run build` | production build into `dist/` |

## End-to-end tests

Browser tests against the real backend in mock mode ([tests/e2e/](../tests/e2e/)):

```powershell
cd frontend; npm run build; cd ..\tests\e2e
npm install
npx playwright install chromium
$env:E2E_PYTHON = "..\..\backend\.venv\Scripts\python.exe"
npx playwright test
```

## Linux backend and helper

In production (`WAP_MODE=linux`) the web app talks to the root daemon `wap-helper` over `/run/wap/helper.sock`;
only the helper runs `ip`, `iw` and `hostapd`. Details: [architecture §3](architecture.md#linux-implementation-phase-4).

How it is tested without WiFi hardware:

| Level | Where | What |
|---|---|---|
| Simulated Linux system | every OS (`pytest`) | `backend/tests/helper_fakes.py` simulates `ip`/`iw` state and hostapd processes; tests cover apply, rollback, failures, address moves, watchdog, and the whole web app on top of the helper |
| Parsers | every OS | recorded-style `iw` output for hwsim, a MediaTek-like, an Intel-like and a non-AP card, and real output of an Intel AX210, in `backend/tests/fixtures/helper/` |
| Real Unix socket | Linux CI | `backend/tests/test_helper_server.py`: peer-UID check, framing, garbage input |
| `mac80211_hwsim` | Linux CI, as root | [tests/integration/](../tests/integration/): real hostapd on simulated kernel radios, multi-SSID, bridges, WPA2 and WPA3 clients, rollback, watchdog, ACS |

The hwsim tests need root and change the network configuration of the machine (they create network namespaces,
veth pairs and bridges), so they only run in the CI job `hwsim` or a throwaway Linux VM:

```sh
sudo modprobe mac80211_hwsim radios=3 && sudo iw reg set DE
sudo WAP_HWSIM=1 backend/.venv/bin/python -m pytest tests/integration -v
```
## Release bundle and installer

```sh
(cd frontend && npm ci && npm run build)
bash deploy/build-release.sh          # Linux: dist/wap-<version>.tar.gz (+ .sha256)
```

The bundle contains the application wheel and pre-built dependency wheels (CPython 3.12–3.14, x86_64, glibc and
musl), the built web interface, `deploy/`, `proxmox/` and `docs/`. Pushing a tag `v<version>` (matching
`backend/pyproject.toml`) runs the full CI pipeline and then publishes the bundle and `TEST_REPORT.md` as a
GitHub release (CI job `release`; it only runs when all test jobs are green).

Installer tests (CI jobs `scripts` and `system`): shellcheck, `systemd-analyze verify`, a dry run of
`proxmox/create-container.sh`, and [tests/install/](../tests/install/), which installs the bundle in Alpine and
Debian containers with a real init system and a simulated WiFi card (root, docker and `mac80211_hwsim` needed).

## Code map

| Path | Content |
|---|---|
| `wap/core/` | stdlib-only: data types, validation against hardware capabilities, hostapd config rendering (shared with the privileged helper) |
| `wap/backends/` | `WifiBackend` interface, `mock/` simulation, `linux/` client for the helper |
| `wap/helper/` | privileged `wap-helper` daemon (root, stdlib + `wap.core` only): socket server, operation allowlist, `iw`/`ip` parsers, hostapd supervision, bridges |
| `wap/services/` | config workflow (apply/rollback/revisions), auth, backup, clients, audit, hardware inventory, diagnostics report (`wap-admin diagnose`) |
| `tests/make_test_report.py` | builds `TEST_REPORT.md` from the JUnit results of a CI run (CI job `report`) |
| `wap/api/` | FastAPI routers and schemas |
| `wap/db/`, `wap/migrations/` | SQLAlchemy models, Alembic migrations |
| `wap/security/` | Argon2id passwords, encryption, log redaction |
| `frontend/src/api/` | API client (CSRF, errors), types, TanStack Query hooks |
| `frontend/src/pages/` | Dashboard, WiFi Networks, Radios, Clients, System, Administration, Login |
| `frontend/src/components/` | layout, pending-changes/apply bar, simulation banner, UI primitives |
