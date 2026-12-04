# Architecture: Linux Multi-SSID WiFi Access Point

Requirements: [../spec.md](../spec.md)

## 0. Summary

- The app consists of two processes inside one Proxmox container: an unprivileged **web app** (FastAPI + React)
  and a tiny root **helper** that is the only part that touches the WiFi hardware. The helper drives `hostapd`.
- Each network the AP should serve (e.g. LAN, IoT, Guest) is handed to the container by Proxmox as an
  extra virtual network card. Inside the container the app bridges each WiFi network (SSID) to one of those cards.
  The Proxmox host is configured once by the admin; the app never changes it.
- Everything is developed and tested against a **simulated hardware layer (mock mode)**. In CI, the real Linux code
  additionally runs against **kernel-simulated WiFi radios (`mac80211_hwsim`) with real hostapd**. Neither of these
  is real hardware; the first real test happens on the colleague's Proxmox host.
- Biggest risks: the actual WiFi card (many cards support only one AP network and no 5 GHz AP mode) and moving a
  WiFi card into an LXC container, which is less established than passing it to a VM.

Decisions and deviations from the spec (D1-D9): [decisions.md](decisions.md). Risks (R1-R10), open questions
(O2-O8) and phases: [roadmap.md](roadmap.md).

---

## 1. Answers to the key questions (spec §16)

### Q1. Is Alpine Linux suitable?

Yes, see [ADR-003](decisions.md#adr-003-alpine-linux-recommended-debian-supported).

### Q2. How is the container connected to the networks?

Proxmox gives the container one virtual NIC (a `veth` pair) per network that should get WiFi. The host-side end is
attached to a host bridge (`vmbrX`) or, alternatively, to a VLAN on a VLAN-aware bridge. Inside the container these
appear as `eth0`, `eth1`, … The container **cannot** see host bridges or their names.

```
# /etc/pve/lxc/<id>.conf  (set via GUI or pct; example)
net0: name=eth0,bridge=vmbr0,ip=dhcp,firewall=0          # management + e.g. "LAN"
net1: name=eth1,bridge=vmbr1,ip=manual,firewall=0        # e.g. "IoT"   (no IP!)
net2: name=eth2,bridge=vmbr0,tag=30,ip=manual,firewall=0 # e.g. "Guest" as VLAN 30 on vmbr0
```

Important: `firewall=0` (or at least the firewall option `macfilter: 0`). With Proxmox's MAC filter active, frames from
WiFi clients (whose MAC addresses are not the container's) are dropped silently.

### Q3. How do multiple networks get into the container?

As above: one `netN` entry per network, added by the admin on the host (GUI: *Container → Network → Add*).
The app detects all `ethN` interfaces automatically and offers them as **uplinks**. The admin gives each uplink a
human-readable label in the UI (e.g. "IoT (vmbr1)"), because the container cannot know the host bridge name.

Only the management uplink has an IP address. Other uplinks are pure layer-2 ports, so client networks cannot reach
the admin UI. The app warns if an SSID is attached to the management uplink.

### Q4. How are WiFi interfaces and virtual AP interfaces managed?

**Getting the card into the container:** the whole wireless PHY must be moved into the container's network namespace.
Two options, both documented in `proxmox/`:

1. **LXC `phys` device (primary):** raw lines in `/etc/pve/lxc/<id>.conf`:
   ```
   lxc.net.10.type: phys
   lxc.net.10.link: wlp3s0
   lxc.net.10.name: wlp3s0
   lxc.net.10.flags: up
   ```
   For wireless devices LXC moves the entire wiphy (it calls `iw phy <phy> set netns <pid>`, so `iw` must be installed
   on the host). When the container stops, LXC tries to move the interface back by a plain netlink move, which does
   not work for WiFi interfaces; the kernel returns the wiphy only when the container's network namespace is
   destroyed, **under the name it had in the container**. `name` must therefore equal `link`, and nothing in the
   container may rename the interface ([ADR-007](decisions.md#adr-007-the-cards-interface-keeps-its-host-name)).
2. **Proxmox hookscript (fallback):** a `post-start` hook runs `iw phy <phy> set netns <container-pid>`.

**VM alternative:** if LXC passthrough proves unreliable, the same app runs unchanged in a small VM with the PCIe card
passed through (requires IOMMU). Only the Proxmox-side documentation differs. The colleague uses the container
([ADR-002](decisions.md#adr-002-lxc-container-first-vm-as-fallback)).

**Inside the container:** the helper writes one hostapd config per radio. The first BSS uses the interface the card
already has, e.g. `wlp3s0`, unchanged (only if the card has none, the helper creates `wap<n>`); additional SSIDs are
`bss=` sections, for which hostapd itself creates virtual AP interfaces (`wap0_1`, `wap0_2`, …). BSSIDs are
derived from the card's MAC address by hostapd. Unused/disabled SSIDs are simply not rendered.

Radios are identified by their **permanent MAC address**, not by `phyN` name, because PHY numbering changes when a
device is moved between namespaces or the driver reloads.

### Q5. How does dynamic SSID-to-network assignment work?

For every uplink used by at least one enabled SSID, the helper ensures a local bridge exists inside the container:

```
br-eth1  =  eth1 (veth to host vmbr1)  +  wap0_1 (SSID "IoT")  +  wap1 (SSID "SmartHome")
```

hostapd adds each BSS interface to its bridge via the `bridge=` option. Several SSIDs (even on different radios) can
use the same bridge. Bridges are created at runtime by the helper from the desired state stored in the database, so
nothing depends on `/etc/network/interfaces` (which Proxmox regenerates on container start anyway).

Reassigning an SSID to another uplink = config change → validate → apply (restart of that radio's hostapd).

### Q6. Limitations with multiple SSIDs and bands

| Limitation | Source | How the app handles it |
|---|---|---|
| Max. number of AP interfaces per radio | `iw list` → *valid interface combinations* (e.g. `#{ AP } <= 8`) | Validation error; UI shows "x of y SSIDs used". |
| All SSIDs on a radio share one channel/band | Physics/driver (`#channels <= 1`) | Model D1: channel is a radio property. |
| A single-radio dual-band card can serve only one band at a time | Hardware | Radio has *one* band setting; true simultaneous 2.4+5 GHz needs two PHYs (two cards or a dual-PHY card). |
| AP mode not supported at all / only on some bands | `iw list` → supported interface modes, frequency flags `no IR` | Radio shown as "not usable as AP" / band hidden. Typical for Intel AX2xx/BE2xx on most 5 GHz channels. |
| DFS channels (5 GHz, 52–144) | Regulatory `radar detection` flag | Only offered if driver supports DFS; UI warns about 1–10 min CAC wait before the AP goes live. |
| Auto channel selection | Needs driver survey support (`hostapd channel=acs_survey`) | Offered only if capability detected; else manual channel only. |
| Max. TX power | Regulatory limit per channel + driver | Slider bounded by reported limit; "auto" (driver default) is the default. |
| WPA3 (SAE) | Driver/firmware support (`SAE` in `iw list` features or hostapd capability) | WPA3 options only shown if supported; WPA2-PSK always available. |
| Channel width (40/80 MHz) | HT/VHT/HE capabilities | Offered per capability; 20 MHz is safe default. |

### Q7. Secure privileged WiFi control

```mermaid
flowchart LR
  B[Browser] -- HTTPS + session cookie + CSRF --> W[wap-web<br/>user: wap, no root]
  W -- JSON over Unix socket<br/>/run/wap/helper.sock<br/>peer-UID checked --> H[wap-helper<br/>root, stdlib only]
  H -- argv, no shell --> T[ip / iw]
  H -- spawns & supervises --> HA[hostapd per radio]
  H -- control socket --> HA
```

- `wap-web` runs as system user `wap`. It has no capabilities and cannot write system files.
- `wap-helper` runs as root, listens on a Unix socket (mode 0660, group `wap`) and verifies the caller's UID via
  `SO_PEERCRED`.
- The helper exposes a **fixed set of operations**, e.g. `get_capabilities`, `get_interfaces`, `get_stations`,
  `apply_config(desired_state)`, `rollback()`, `get_status`. There is no generic "run command" operation.
- The helper **re-validates** all input (interface names `^[a-z0-9][a-z0-9_.-]{0,14}$`, channel within capability
  list, etc.) and **renders the hostapd config itself** from structured data. This way an attacker controlling
  `wap-web` still cannot inject arbitrary hostapd directives (e.g. via a newline in an SSID). SSIDs are written
  hex-encoded (`ssid2=`), passphrases are restricted to printable ASCII without control characters.
- External commands are run with fixed argv lists via `subprocess.run([...], shell=False)` and absolute paths.
- The helper uses only the Python standard library (minimal attack surface and no dependency updates for the
  root process).
- Inside an unprivileged LXC container, "root" is already an unprivileged UID on the host. Most nl80211 operations
  only need `CAP_NET_ADMIN` within the container's own user namespace. *(Needs verification on real hardware.)*

### Q8. Mock mode structure

```mermaid
flowchart TB
  API[REST API / services] --> IF{{WifiBackend interface}}
  IF --> M[MockBackend<br/>in-memory, profile from mock/*.yaml]
  IF --> L[LinuxBackend<br/>client for wap-helper]
  L --> H[wap-helper] --> K[Linux kernel / hostapd]
```

- `WifiBackend` is a Python protocol: `list_radios()`, `list_uplinks()`, `list_stations()`, `apply(desired_state)`,
  `rollback()`, `service_status()`, `system_info()`.
- `MockBackend` loads a **hardware profile** from `mock/` (YAML) and keeps all state in memory. Profiles shipped:
  - `default.yaml`: two radios: a capable dual-band MediaTek-like radio (8 APs, 2.4/5 GHz, DFS, WPA3, ACS) and a
    limited radio (1 AP, 2.4 GHz only, no WPA3); three uplinks.
  - `single-radio-limited.yaml`, `no-ap-support.yaml`, `many-uplinks.yaml` for limitation tests.
  - `intel-ax210.yaml`: matches the real `iw list` output of the colleague's card (checked by a test).
- Simulated clients appear on enabled SSIDs with drifting RSSI, connect/disconnect randomly (seeded for tests).
- **Fault injection** (via profile or a mock-only API endpoint): failing apply, hostapd crash, uplink disappearing.
  This makes rollback testable.
- Mock mode never calls `subprocess`, never opens the helper socket and never writes outside its data directory.
  It is chosen with `WAP_MODE=mock`; the Linux backend refuses to start on non-Linux systems.
- Visibility: `/api/v1/status` returns `mode`; the UI shows a permanent orange **"SIMULATION – no real hardware"**
  bar plus a badge in the page title. The login page shows it as well.

### Q9. Backend and frontend architecture

See §3 (components), §5 (API), §6 (frontend).

### Q10. Necessary automated tests

See §8.

### Q11. Deployment

See §9.

---

## 2. Overall architecture

```mermaid
flowchart TB
  subgraph Host[Proxmox host]
    vmbr0[vmbr0 LAN]
    vmbr1[vmbr1 IoT]
    WIFI[(PCIe WiFi card<br/>phy moved into container)]
    subgraph CT[LXC container: Alpine]
      eth0[eth0 mgmt + LAN]
      eth1[eth1 IoT]
      subgraph App
        WEB[wap-web :8443<br/>FastAPI + React UI<br/>SQLite]
        HELP[wap-helper root]
      end
      HA1[hostapd radio A]
      BR0[br-eth0] --- eth0
      BR1[br-eth1] --- eth1
      HA1 -- "wap0 SSID Private" --> BR0
      HA1 -- "wap0_1 SSID IoT" --> BR1
      WEB <--> HELP
      HELP --> HA1
    end
    eth0 -. veth .- vmbr0
    eth1 -. veth .- vmbr1
    WIFI --- HA1
  end
  Admin((Admin browser)) -- HTTPS --> WEB
  Phone((WiFi clients)) -. radio .- WIFI
```

Note: the management IP is configured on the bridge (`br-eth0`) once `eth0` is bridged. The helper moves the IP from
`eth0` to `br-eth0` when it creates that bridge and restores it on rollback. *(Proxmox-dependent; covered in risk R4.)*

## 3. Component overview

### Backend (`backend/wap/`)

| Module | Responsibility |
|---|---|
| `main.py` | App factory, middleware (security headers, CSRF, request size limits), serves built frontend |
| `settings.py` | Configuration from `/etc/wap/wap.toml` + env (`WAP_MODE`, paths, port, timeouts) |
| `db/` | SQLAlchemy 2.0 models, session handling, **Alembic** migrations |
| `services/auth.py`, `security/`, `cli.py` | Argon2id hashing, sessions, CSRF, login rate limiting, encryption, log redaction, `wap-admin` CLI (reset password, diagnose) |
| `core/` | Stdlib-only, shared with the helper: capability model, **validator** (config vs. radio capabilities), hostapd renderer, wire format |
| `api/` | FastAPI routers and Pydantic schemas |
| `services/config.py` | Working copy vs. last applied revision, diff, apply state machine, rollback |
| `services/backup.py` | Export/import (encrypted), revision history |
| `services/audit.py` | Audit log with secret redaction |
| `services/clients.py` | Merges station info + neighbor table, filters |
| `backends/base.py` | `WifiBackend` protocol |
| `backends/mock/` | `MockBackend`, profile loader, client simulator, fault injection |
| `backends/linux/` | `LinuxBackend` = helper socket client |
| `helper/` | **Privileged daemon** (stdlib only): socket server, op allowlist, re-validation, `iw`/`ip` parsers, hostapd supervisor + control-socket client |
| `logging_setup.py` | Logging with secret redaction on every handler |

hostapd is queried through its **control socket** (same protocol as `hostapd_cli`: `STATUS`, `ALL_STA`), avoiding
subprocess parsing. `iw dev <if> station dump` serves as fallback/supplement for signal values.

### Linux implementation (phase 4)

| Part | Module | Notes |
|---|---|---|
| Wire format | `core/wire.py` | Dataclasses ⇄ JSON; decoding is strict (unknown keys, wrong types and values outside a `Literal` are rejected). |
| Socket server | `helper/server.py` | One JSON request per connection; peer UID via `SO_PEERCRED` (root + user `wap`); socket `0660 root:wap`. Linux only. |
| Allowlist | `helper/ops.py` | `ping` plus exactly the `WifiBackend` methods; request size limit; internal errors are logged, never echoed. |
| Operations | `helper/core.py` | Detection, apply/rollback, runtime. Re-validates with `validate_state` against **freshly detected** capabilities. |
| Parsers | `helper/parsers.py` | `iw list`/`iw dev`/`iw reg get`, `ip -j`, hostapd control replies. Pure functions, fixture-tested. |
| hostapd | `helper/hostapd.py` | One foreground process per radio; readiness via control socket (`ENABLED`, or `DFS` = radar check running); watchdog restarts a crashed hostapd at most 3× in 10 min, then reports the radio as failed. Passphrases are masked in hostapd output before it is logged or returned. |
| Bridges | `helper/network.py` | `br-<uplink>` with the uplink's MAC; global addresses and non-kernel routes move from the uplink to the bridge and back (R4). |
| Commands | `helper/tools.py` | Only `ip`, `iw`, `hostapd`, from fixed system directories, argv lists, no shell, fixed environment. |
| Client | `backends/linux/` | `LinuxBackend`: one socket request per method; maps helper errors to `ApplyError`/`BackendError`. |

Capability detection from `iw list`: AP mode and SSID limit from *supported interface modes* and *valid interface
combinations* (capped at 16); bands, channel flags and power limits from *Frequencies* (2.4/5 GHz only); widths from
HT40/VHT capabilities; DFS from *radar detect widths*; WPA3 from the BIP-CMAC cipher plus AP authentication-frame
support; ACS from channel busy times in `iw dev <if> survey dump`. The radio ID is the permanent MAC from
`/sys/class/ieee80211/<phy>/macaddress`. See risk R9.

Apply on Linux: validate → stop radios whose rendered config changed or that are no longer wanted → create/remove
bridges → write configs (`/run/wap/conf/*.conf`, mode 0600) → start hostapd → wait for readiness (30 s, 90 s with
ACS) → set TX power with `iw` (no restart needed). Unchanged radios keep running. The last applied state is kept in
memory for `rollback` and in `/run/wap/state.json` (0600, tmpfs) so a restarted helper restores it. If hostapd fails
with "Failed to set country code" (unprivileged container), the helper retries once without `country_code`; on a DFS
channel this is impossible and reported as an error.

### Start sequence of a radio

Runs before every hostapd start: apply, rollback, restore and watchdog restart
([ADR-005](decisions.md#adr-005-ap-mode-and-regulatory-domain-before-hostapd)).

1. Use the card's existing interface (never renamed); create `wap<n>` only if the card has none.
2. If it is not in AP mode: interface down, `iw dev <if> set type __ap`, interface up.
3. If the configured country does not apply yet: `iw reg set <country>`. A failure (unprivileged container) is ignored.
4. If `iw reg get` lists the card as `self-managed` and without a country: `iw dev <if> scan`, up to 3 times, until it
   reports one. Otherwise the start fails with an explanation.
5. Start hostapd with the country of the firmware (self-managed) or the configured country. The interface is not taken
   down after step 2.

A scan can change which channels are allowed. For a self-managed radio that is not running, `apply` therefore checks
everything except channel permissions first, runs steps 1-4 and then validates against the new capabilities. A helper
that starts without a saved state runs steps 2-4 so that the web app sees the right channels. Tested with a simulated
firmware only; **not verified on an AX210**.

### Apply state machine

```mermaid
stateDiagram-v2
  [*] --> Saved: change saved (working copy)
  Saved --> Validating: Apply clicked
  Validating --> Saved: validation errors shown
  Validating --> Applying
  Applying --> Active: hostapd ENABLED for all radios
  Applying --> RollingBack: start fails / timeout
  RollingBack --> RolledBack: last good config running
  RollingBack --> Error: rollback failed too
  Active --> Unavailable: hostapd died / radio vanished
  Unavailable --> Active: supervisor restart OK
```

UI labels map to the states required in spec §10: *Configuration saved, being validated, being applied, WiFi active,
WiFi unavailable, Error applying configuration, Rollback performed.*

Apply procedure (Linux): (1) fetch fresh capabilities, validate; (2) persist revision as `pending`; (3) helper
snapshots currently running configs as last-known-good; (4) helper ensures bridges, renders configs, restarts changed
radios only; (5) wait until each hostapd reports `state=ENABLED` (timeout 30 s; DFS CAC → state "waiting for radar
check" with longer timeout); (6) success → revision `applied`; failure → restore snapshot, restart, revision `failed`,
state *Rollback performed*.

## 4. Data model

```mermaid
erDiagram
  RADIO ||--o{ NETWORK : hosts
  UPLINK ||--o{ NETWORK : "bridged to"
  USER ||--o{ SESSION : has
  USER ||--o{ AUDIT_EVENT : causes
  CONFIG_REVISION }o--|| USER : "created by"

  RADIO {
    string id PK "permanent MAC"
    string phy_name "last seen, informative"
    bool enabled
    string band "2g | 5g"
    int channel "0 = auto (if ACS supported)"
    int channel_width "20 | 40 | 80"
    int tx_power_dbm "null = driver default"
  }
  NETWORK {
    uuid id PK
    string ssid "1-32 bytes UTF-8"
    bool enabled
    string security "wpa2 | wpa2_wpa3 | wpa3"
    bytes passphrase_enc "Fernet-encrypted"
    bool hidden
    string radio_id FK
    string uplink_id FK
    int position "order within radio"
  }
  UPLINK {
    string id PK "interface name, e.g. eth1"
    string label "admin-defined, e.g. IoT (vmbr1)"
    bool is_management "detected: has IP / default route"
    bool present "currently visible"
  }
  CONFIG_REVISION {
    int id PK
    datetime created_at
    string state "pending | applied | failed | rolled_back"
    json snapshot "full desired state, secrets encrypted"
    string comment
  }
  USER {
    int id PK
    string username
    string password_hash "argon2id"
    bool must_change_password
  }
  SESSION {
    string token_hash PK "SHA-256 of cookie value"
    int user_id FK
    string csrf_token
    datetime created_at
    datetime last_seen_at
    string client_ip
    string user_agent
  }
  AUDIT_EVENT {
    int id PK
    datetime ts
    int user_id FK
    string action
    string target
    json details "redacted"
    string result
    string client_ip
  }
```

Also: `login_attempt` (rate limiting, survives restarts) and `setting` (key/value: session timeouts, country display).
Radio *capabilities* are not stored; they are read live from the backend (cached briefly).

**Working copy model:** the `radio`/`network`/`uplink` tables are the editable working copy. "Unapplied changes" =
diff between the working copy and the latest `applied` revision. *Discard* restores the working copy from that
revision. This gives the "save → validate → confirm → apply" flow required by spec §10.

## 5. API concept

REST/JSON under `/api/v1`, documented automatically via OpenAPI (Swagger UI only enabled in mock/dev mode).
All endpoints except `login`, `GET session` and `healthz` require a valid session; all state-changing requests require
the `X-CSRF-Token` header.

| Area | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `POST /auth/logout`, `GET /auth/session`, `POST /auth/password`, `GET /auth/sessions`, `DELETE /auth/sessions/{id}` |
| Status | `GET /status`: mode (mock/linux), apply state, counts, radio/uplink health, uptime |
| Radios | `GET /radios`, `GET /radios/{id}` (incl. capabilities & limitations), `PATCH /radios/{id}`, `GET /radios/{id}/channels?band=` |
| Networks | `GET /networks`, `POST /networks`, `GET/PATCH/DELETE /networks/{id}`, `PUT /networks/{id}/passphrase` |
| Uplinks | `GET /uplinks`, `PATCH /uplinks/{id}` (label) |
| Clients | `GET /clients?network=&radio=` (UI polls every 5 s) |
| Config | `GET /config/changes` (diff), `POST /config/validate`, `POST /config/apply`, `POST /config/discard`, `GET /config/state`, `GET /config/revisions`, `GET /config/preview` (rendered hostapd configs, passphrases masked) |
| Backup | `POST /backup/export` (body: export password) → encrypted file, `POST /backup/import` (multipart) → becomes working copy, must then be applied |
| System | `GET /system/info`, `GET /system/interfaces`, `GET /system/services`, `GET /system/regulatory` |
| Audit | `GET /audit?limit=&before=` |
| Health | `GET /healthz` → `{"ok": true}`, nothing else |

Passphrases are **write-only**: never included in any response. Validation errors return HTTP 422 with field paths
and human-readable messages (e.g. `"radio 'Intel AX210': only 1 AP interface supported, 2 enabled"`).

## 6. Frontend concept

**Stack:** Vite, React, TypeScript (strict), Tailwind CSS, React Router, TanStack Query (server state, polling),
React Hook Form + Zod (forms; server remains authoritative), Vitest + Testing Library + MSW, Playwright for E2E.

**Layout** (router-UI style): left sidebar navigation (collapses into a menu on phones), top bar with AP status, mode
badge and user menu. A sticky **"N unapplied changes – Review · Apply · Discard"** bar appears whenever the working
copy differs from the running config. In mock mode there is a permanent orange simulation bar.

| Page | Content |
|---|---|
| Dashboard | Status cards (overall AP state, active SSIDs, clients, radios, uplinks, uptime, system), last apply result |
| WiFi Networks | Table/cards of SSIDs (state, radio, band, uplink, security, clients); create/edit dialog; enable toggle; change password; delete with confirmation |
| Radios | One card per radio: band, channel (only allowed channels, DFS marked), width, TX power, capability table, limitations ("max 1 SSID", "no 5 GHz AP") and regulatory info |
| Clients | Auto-refreshing table: MAC, SSID, radio, uplink, connected time, RSSI (with signal bars), IP or "unknown"; filters by SSID and radio |
| System | OS, kernel, hostapd version, WiFi hardware & driver, interfaces, service status, backup export/import, revision history, audit log |
| Administration | Username, change password, active sessions (revoke), logout, session timeout |

Unsupported options are hidden or disabled with an explanation, never offered (spec §5).
UI language: English by default; see open question O3 in [roadmap.md](roadmap.md#open-questions).

## 7. Security concept

| Threat / requirement | Measure |
|---|---|
| Password storage | Argon2id (`argon2-cffi`, OWASP parameters) |
| Initial credentials | Installer generates a random password, stores it in `/root/wap-initial-password` (0600); change forced on first login; `wap-admin reset-password` CLI for recovery |
| Session security | 256-bit random token; only its SHA-256 stored; cookie `HttpOnly; Secure; SameSite=Strict; Path=/`; idle timeout 30 min, absolute 12 h; rotation on login and password change; sessions listable/revocable |
| CSRF | Per-session token in `X-CSRF-Token` header for all non-GET requests + `Origin` check + SameSite=Strict |
| Brute force | Per-username and per-IP counters; exponential delay, lockout 15 min after 5 failures; generic error message; constant-time checks |
| Transport | HTTPS on port 8443 with self-signed cert generated at install (replaceable); HSTS once a real cert is configured |
| WiFi passphrases | Write-only via API; encrypted at rest with Fernet key `/var/lib/wap/secret.key` (0600, user `wap`); plain text exists only in the root-owned rendered hostapd configs under `/run/wap` (0600, tmpfs). Honest limitation: root inside the container can read them. Doing so is unavoidable, since hostapd needs them. |
| Logs / audit | Logging filter redacts known secret fields and values; audit entries record *that* a passphrase changed, never the value |
| Information disclosure | No server/version headers; system info only after login; generic 404/401; Swagger disabled in production |
| Web hardening | CSP `default-src 'self'`, `X-Frame-Options: DENY`, `X-Content-Type-Options`, `Referrer-Policy: no-referrer`, request body size limits |
| Privilege separation | See Q7: unprivileged web app, root helper with allowlisted ops, re-validation, no shell |
| Input validation | Pydantic strict models on every endpoint; helper re-validates; SSID/passphrase character rules prevent config injection |
| Network exposure | The admin UI listens on all IPv4 and IPv6 addresses (`::` dual stack with IPv4 fallback, configurable), but only the management uplink has IP addresses in the container, so it is reachable only from the management network (and from SSIDs bridged to it, which the UI warns about). Binding to the management IP itself was dropped: it breaks when DHCP changes the address and adds no protection. |
| Supply chain | Locked dependency versions with hashes; `pip-audit`, `npm audit`, `bandit`, `shellcheck` in CI |

## 8. Test concept

| Level | Tooling | Covers | Runs |
|---|---|---|---|
| Backend unit | pytest | validator (all limitation rules), renderer (golden-file hostapd configs), redaction, crypto, parsers for `iw list`/`iw dev`/hostapd output (fixtures incl. real-world samples) | Windows + CI |
| API integration | pytest + httpx TestClient, MockBackend | auth flows, CSRF, lockout, session expiry, cookie flags, SSID CRUD, bridge assignment, apply/rollback with fault injection, backup/restore round-trip, error handling | Windows + CI |
| Helper | pytest | op allowlist, rejection of malicious input, argv construction (fake executor), socket peer-cred check | logic on Windows, socket tests in CI (Linux) |
| Frontend unit/component | Vitest + Testing Library + MSW | forms & validation messages, unsupported options hidden, filters, pending-changes bar, mock badge | Windows + CI |
| E2E | Playwright against app in mock mode | login → create SSID → apply → client appears → rollback scenario; mobile viewport | CI (optionally Windows) |
| Linux integration | GitHub Actions Ubuntu VM, `mac80211_hwsim` (2–3 simulated radios), real hostapd + wpa_supplicant in a separate netns as client | LinuxBackend + helper end-to-end: capability detection, multi-BSS, bridging, client association, station listing, rollback | CI only (*see R6*) |
| Install | Alpine & Debian containers in CI | `install.sh` idempotency, users/permissions, service files, upgrade, uninstall | CI only |
| Static/security | ruff, mypy, bandit, pip-audit, eslint, tsc, npm audit, shellcheck | — | CI |

**Test report:** JUnit XML + coverage reports are aggregated into `TEST_REPORT.md` (attached to every release) with a
*verification level* per feature: `unit/mock` · `hwsim (simulated kernel radio)` · `real hardware: NOT VERIFIED`.
The report never labels hwsim or mock results as hardware-tested.

## 9. Deployment concept

**Release package** (`wap-<version>.tar.gz`, built by GitHub Actions on tag):
backend source + pre-built wheels for `musllinux` and `manylinux` (x86_64; arm64 optional), built frontend, `deploy/`,
`proxmox/`, `docs/`, `TEST_REPORT.md`, SHA256 checksums.

**Installation in the container** (`deploy/install.sh`, idempotent, also used for upgrades):

1. Detect OS (Alpine/OpenRC or Debian/systemd); install `hostapd iw iproute2 python3 openssl`.
2. Disable the distribution's own hostapd service (the helper supervises hostapd).
3. Create system user/group `wap`; directories `/opt/wap` (code + venv), `/etc/wap` (config, TLS), `/var/lib/wap`
   (DB, secret key, backups), `/run/wap` (runtime, tmpfs).
4. Create venv from bundled wheels (offline-capable); run Alembic migrations.
5. Generate secret key, TLS certificate, initial admin password (first install only).
6. Install `wap-helper` and `wap-web` services (OpenRC scripts with `supervise-daemon`, logging via syslog /
   systemd units with hardening options that need no namespaces, since unprivileged LXC containers often cannot
   create them) and start them.

Implemented in phase 5: `deploy/install.sh` (POSIX sh), `deploy/uninstall.sh`, `deploy/openrc/`, `deploy/systemd/`,
`deploy/build-release.sh` (bundle with wheels for CPython 3.12–3.14, x86_64 glibc + musl) and the CI job *release* (tags `v*`).
Tested by the CI job *system*: the bundle is installed in Alpine (OpenRC) and Debian (systemd) containers with a real
init system, an extra uplink and a simulated WiFi card moved into the container's network namespace; the test covers
first login, apply, a WiFi client, service restart, container restart, upgrade and uninstall. User-facing docs:
[install.md](install.md), [proxmox.md](proxmox.md).

**Proxmox host side** (`proxmox/`, run by the admin, never by the app):

- `create-container.sh`: creates the Alpine container from the official template with the chosen NICs
  (`firewall=0`), adds the `lxc.net.N.type: phys` lines for the selected WiFi device after confirmation.
- `lxc-wifi.conf.example`, `wap-wifi-hook.sh` (hookscript fallback).
- Host prerequisites documented: `apt install iw` on the host, regulatory domain via
  `/etc/modprobe.d/cfg80211.conf` (`options cfg80211 ieee80211_regdom=DE`), make sure no host service
  (NetworkManager, wpa_supplicant) uses the card, bridge/VLAN examples for `/etc/network/interfaces`.
- VM-passthrough variant documented as alternative.

**Backup & restore:** (a) in-app export/import of the configuration (encrypted with an admin-chosen password,
including passphrases), (b) automatic revision history (last 50), (c) documented Proxmox `vzdump` of the whole
container.

## 10. Project structure

```
wifi_access_point/
├── backend/
│   ├── wap/                 # FastAPI app (see §3), incl. wap/helper/ and wap/migrations/ (Alembic)
│   ├── tests/               # unit + API tests
│   └── pyproject.toml
├── frontend/
│   ├── src/ (pages/, components/, api/, hooks/, *.test.tsx)
│   └── package.json
├── mock/                    # hardware profiles (YAML)
├── tests/
│   ├── e2e/                 # Playwright
│   ├── integration/         # hwsim + real hostapd (Linux CI)
│   └── install/             # installer tests (Alpine/Debian containers)
├── deploy/
│   ├── install.sh, uninstall.sh
│   ├── openrc/, systemd/
│   └── templates/           # hostapd + network config templates (reference)
├── proxmox/                 # host-side scripts & examples
├── docs/                    # architecture, install, proxmox, network, user manual, security, troubleshooting
├── .github/workflows/       # ci.yml (tests, test report, release on tags)
├── AGENTS.md, CLAUDE.md, README.md, spec.md
```

Unit tests live next to their code (`backend/tests`, `frontend/src`) as is customary for Python/Vite tooling; `tests/`
holds the cross-cutting suites.

## 11. Classification of functions

| Category | Functions |
|---|---|
| **Implementable with certainty** (fully testable without hardware) | Web UI, authentication & sessions, CSRF, rate limiting, data model, validation logic, hostapd config generation, revisions/backup/restore, audit log, mock mode, installer logic, CI/release |
| **Hardware-/driver-dependent** | Number of SSIDs per radio, 5 GHz AP mode, DFS, ACS, WPA3/SAE, channel widths, TX power control, signal values, BSSID assignment for multi-BSS |
| **Proxmox/LXC-dependent** | Moving the wiphy into the container, nl80211 permissions in an unprivileged container, regulatory domain, bridging veth + WLAN inside the container, management-IP move to bridge, MAC filtering on veth, behaviour on container restart/host reboot |
| **Only testable in simulation** (before colleague's deployment) | Everything in the two rows above. hwsim covers kernel/hostapd interaction (multi-BSS, bridging, association, station listing) but not real drivers, firmware, RF behaviour or LXC namespace moves. |

## 12. Assumptions

x86_64 Proxmox VE 8/9 host; one admin user; IPv4/IPv6 handled by existing infrastructure; the
WiFi card is used exclusively by this container; English UI acceptable.
