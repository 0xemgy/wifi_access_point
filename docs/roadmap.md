# Roadmap

Phases 1-6 were tested with simulated hardware only, see [TEST_REPORT.md](../TEST_REPORT.md).

## Phase 1 — Architecture ☑

Exit criterion: the architecture is approved.

## Phase 2 — Backend core ☑

Models, migrations, auth, MockBackend and profiles, validator, renderer, config/apply/rollback, backup, audit, API,
tests. Exit criterion: pytest green on Windows, CI green.

## Phase 3 — Frontend ☑

All pages, mock badge, pending-changes flow, component tests, Playwright E2E.
Exit criterion: fully operable in mock mode.

## Phase 4 — Linux ☑

Helper, LinuxBackend, parsers, hostapd supervision, bridges, hwsim CI.
Exit criterion: hwsim integration green (or R6 documented).

## Phase 5 — Deployment ☑

Installer, services, Proxmox scripts, release workflow, installer tests.
Exit criterion: release package builds; install tests green on Alpine and Debian.

## Phase 6 — Documentation ☑

Documentation, `TEST_REPORT.md`, deployment checklist and diagnostics for the colleague.
Exit criterion: Definition of Done (spec §17), real-hardware items marked *not hardware-verified*.

## Phase 7 — Real hardware ◐

- ☑ Real hardware profile in `mock/` (`intel-ax210.yaml`)
- ☑ Start sequence for firmware-managed regulatory domains (simulated only, ADR-005)
- ◐ First real deployment ([checklist.md](checklist.md)) and the fixes it needs. Done 2026-12-03 by the colleague
  with v0.1.0; results in [hardware.md](hardware.md#tested-on-real-hardware). Fixed afterwards (mock/CI only, not
  re-tested on the card): logout needed a page reload; automatic channel selection on 5 GHz chose a DFS channel; the
  channel width was shown as 20 MHz after an apply; hostapd failure messages did not name the cause; all helper log
  lines were logged as errors; `wap-admin diagnose` printed settings as Python text (`"True"`). Decided and done
  2026-12-04: admin UI listens on IPv4 and IPv6 (ADR-004), 802.11ax follows the card and 6 GHz is shown (ADR-006).
  Container restart: the helper no longer renames the card, and the documented `lxc.net` lines use `name` = `link`
  (ADR-007, user's decision 2026-12-04); not re-tested on the card. Still open: host reboot untested; the hookscript
  instructions in proxmox.md omit that the storage must allow the content type "snippets" (not changed: user chose
  to keep `lxc.net` as the documented way).

Exit criterion: the colleague confirms a working access point.

## Risks

| # | Risk | Impact | Mitigation |
|---|---|---|---|
| R1 | Colleague's card cannot do (multi-SSID / 5 GHz) AP mode | Feature set severely limited. **Occurred:** the Intel AX210 reports 1 SSID and AP mode only on 2.4 GHz and channels 149-173 | One SSID is enough for the colleague (2026-12-02); capability-driven UI; card recommendations in docs |
| R2 | Moving the wiphy into LXC fails or is unstable (e.g. after host reboot / driver reload). **Occurred** (2026-12-03): after a container stop the card came back to the host as `wap0` and the container did not start | No WiFi in container | The card keeps its host name in the container (ADR-007); hookscript fallback; VM passthrough alternative documented |
| R3 | Some nl80211/hostapd operations need more privileges in an unprivileged container | hostapd fails to start | Known case handled: if the kernel rejects hostapd's country code, the helper retries without it (host regulatory domain applies; DFS then unavailable). Others: diagnose with colleague; fallback privileged container (documented trade-off) or VM |
| R4 | Moving the management IP from `eth0` to `br-eth0` conflicts with Proxmox-managed network config | Lose admin access | Recommendation: keep management on an uplink without SSID, or let the helper handle it with automatic rollback; tested in hwsim CI |
| R5 | Regulatory domain on host is "world" (00) → few channels, low power | Poor 5 GHz. **Occurred:** the colleague's host reports `00` (2026-12-02) | Documented host setting; UI shows current regdomain prominently |
| R6 | `mac80211_hwsim` unavailable on GitHub runners | Fewer Linux integration tests | **Resolved:** available on `ubuntu-24.04` (`linux-modules-extra`); the hwsim and system jobs are pinned to it. Newer runner images may lack the package again. |
| R7 | DFS CAC delays (up to 10 min) look like a failed apply | False rollbacks | Recognise hostapd `DFS` state, extend timeout, show "radar check running" |
| R8 | No real-hardware feedback loop | Bugs found late | Implemented: [checklist.md](checklist.md), `proxmox/host-check.sh`, `wap-admin diagnose` (JSON report without secrets) |
| R9 | Capability detection relies on heuristics over `iw list` text (ACS via survey data, WPA3 via BIP cipher + AP auth frames, DFS via radar detect widths, TX power for mac80211 drivers) | Option offered that the card cannot do, or hidden although possible | Parsers are fixture-tested for several card types; refine with the colleague's `iw list`; apply still fails safely with rollback |
| R10 | After a container stop, the kernel returns the WiFi phy to the host only when the container's network namespace is destroyed; in the system test this took ~110 s with a Debian/systemd container (immediate with Alpine) | Container restarted quickly starts without the card | Documented in troubleshooting (wait for the card before starting); startup restore retries 2 min (hookscript case); Alpine recommended |

## Open questions

| # | Question | For whom | Default if unanswered |
|---|---|---|---|
| O2 | ~~Does the start sequence work on the AX210?~~ Answered 2026-12-03: yes, the firmware found `DE` and AP mode worked on 2.4 and 5 GHz | – | – |
| O9 | How is the WiFi card moved into the colleague's container (`lxc.net.N.type: phys` or hookscript)? Wanted: `/etc/pve/lxc/<vmid>.conf` | Colleague | – |
| O3 | UI language: English, German, or both? | User/colleague | English |
| O4 | Should the admin be able to *reveal* a stored WiFi passphrase (with password re-entry, audited) and show a QR code for guests? | Colleague | No reveal, no QR |
| O5 | Per-SSID extras: hidden SSID, client isolation within an SSID (`ap_isolate`), max clients? | Colleague | Hidden SSID only |
| O6 | Is passive ARP/DHCP observation for client IPs wanted (more code in the root helper)? | Colleague | No, neighbor table only |
| O7 | Which network should the admin UI be reachable on; is a self-signed certificate acceptable? | Colleague | Management uplink, self-signed |
| O8 | Country / regulatory domain | Colleague | DE |
