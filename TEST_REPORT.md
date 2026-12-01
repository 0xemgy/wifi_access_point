# Test report

Generated 2026-12-01 11:02 UTC for commit `f27cb255aab8` ([CI run](https://github.com/0xemgy/wifi_access_point/actions/runs/46631723568)).

> **Not verified on real WiFi hardware.** All results below come from simulated hardware: mock profiles,
> a simulated Linux system, or Linux kernel radios simulated by `mac80211_hwsim`. No test ran on a real WiFi
> card or in a real Proxmox LXC container. See [Not hardware-verified](#not-hardware-verified).

**Overall: 904 tests, 899 passed, 0 failed, 5 skipped.**

## Verification levels

| Level | Meaning |
|---|---|
| mock | Mock: simulated hardware (YAML profiles) or a simulated Linux system; no kernel WiFi involved |
| hwsim | hwsim: Linux kernel WiFi stack with simulated radios (mac80211_hwsim), real hostapd and wpa_supplicant; no real driver, firmware or radio |
| system | System: release bundle installed in a privileged Docker container with a real init system and a simulated radio moved into it (stand-in for the Proxmox LXC container) |
| hardware | Real hardware: a real WiFi card in a real Proxmox LXC container |

## Test suites

| Suite | Level | Tests | Passed | Failed | Skipped | Time |
|---|---|---:|---:|---:|---:|---:|
| Backend: unit, API, helper logic (Ubuntu, Python 3.12) | mock | 211 | 211 | 0 | 0 | 12 s |
| Backend: unit, API, helper logic (Ubuntu, Python 3.13) | mock | 211 | 211 | 0 | 0 | 10 s |
| Backend: unit, API, helper logic (Alpine container) | mock | 211 | 211 | 0 | 0 | 8 s |
| Backend: unit, API, helper logic (Windows) | mock | 211 | 207 | 0 | 4 | 13 s |
| Frontend: unit and component tests (Vitest) | mock | 29 | 29 | 0 | 0 | 1 s |
| End-to-end: browser against the app in mock mode (Playwright) | mock | 7 | 7 | 0 | 0 | 7 s |
| Linux integration: helper + real hostapd on mac80211_hwsim radios | hwsim | 10 | 9 | 0 | 1 | 7 s |
| System: installer + services in an Alpine container, hwsim radio | system | 7 | 7 | 0 | 0 | 66 s |
| System: installer + services in a Debian container, hwsim radio | system | 7 | 7 | 0 | 0 | 227 s |

Not in JUnit form: static checks (ruff, mypy, bandit, pip-audit, ESLint, TypeScript, npm audit, shellcheck,
`systemd-analyze verify`) run in the same CI pipeline and must pass for it to be green.

## Features by verification level

| Feature | Mock | hwsim | System | Real hardware |
|---|---|---|---|---|
| Login, sessions, CSRF, lockout, forced password change | ✅ passed | – | ✅ passed | **not verified** |
| SSID management (create, edit, disable, delete, passphrase) | ✅ passed | – | – | **not verified** |
| Validation against hardware limits (SSID count, bands, channels, DFS, WPA3, TX power) | ✅ passed | ✅ passed | – | **not verified** |
| hostapd configuration generation | ✅ passed | ✅ passed | – | **not verified** |
| Multiple SSIDs on one radio (multi-BSS) | ✅ passed | ✅ passed | – | **not verified** |
| Bridge assignment (SSID to network connection) | ✅ passed | ✅ passed | ✅ passed | **not verified** |
| Management address moved to bridge and back | ✅ passed | ✅ passed | – | **not verified** |
| WPA2 client association | – | ✅ passed | ✅ passed | **not verified** |
| WPA3 (SAE) client association | – | ✅ passed | – | **not verified** |
| Apply, automatic rollback, revision restore | ✅ passed | ✅ passed | – | **not verified** |
| hostapd crash detection and restart | ✅ passed | ✅ passed | – | **not verified** |
| Connected clients list | ✅ passed | ✅ passed | ✅ passed | **not verified** |
| Backup export/import | ✅ passed | – | – | **not verified** |
| Secrets never in logs, API responses, audit log, diagnostics | ✅ passed | ✅ passed | – | **not verified** |
| Privileged helper: allowlist, input checks, peer check | ✅ passed | – | – | **not verified** |
| Installation, services, upgrade, uninstall (Alpine/OpenRC) | – | – | ✅ passed | **not verified** |
| Installation, services, upgrade, uninstall (Debian/systemd) | – | – | ✅ passed | **not verified** |
| WiFi restored after service and container restart | – | – | ✅ passed | **not verified** |
| Web interface on desktop and mobile | ✅ passed | – | – | **not verified** |

## Not hardware-verified

- Any real WiFi card, driver or firmware (capability detection is fixture-tested for several card types, but only hwsim ran for real)
- Moving a real WiFi card into a Proxmox LXC container (`lxc.net.N.type: phys`, hookscript)
- Unprivileged LXC container permissions (tests used privileged Docker containers)
- Regulatory domain behaviour on the colleague's host; DFS radar detection on real channels
- Automatic channel selection (ACS): hwsim provides no survey data, so it is only unit-tested
- Radio range, throughput, transmit power effects, roaming between SSIDs
- Client IP addresses on networks other than the management network (by design usually unknown)

## Skipped tests

- `junit-backend-windows`: tests.test_helper_core::test_state_file_is_private – POSIX permissions
- `junit-backend-windows`: tests.test_helper_server::test_round_trip_over_socket – Unix sockets + SO_PEERCRED
- `junit-backend-windows`: tests.test_helper_server::test_rejects_other_users – Unix sockets + SO_PEERCRED
- `junit-backend-windows`: tests.test_helper_server::test_garbage_does_not_kill_the_server – Unix sockets + SO_PEERCRED
- `junit-hwsim`: tests.integration.test_hwsim::test_automatic_channel_selection – ACS not detected for this radio

(Tests that need Linux, root or hwsim are skipped on Windows and run in the Linux jobs instead.)

## Real hardware results

_None yet._ After the first deployment on the colleague's Proxmox host, record here what was tested by hand
(card model, Proxmox version, container type, which features worked) using
[docs/checklist.md](docs/checklist.md).
