# WiFi hardware requirements

The WiFi card decides what the access point can do: how many SSIDs, which bands, whether WPA3 and automatic channel
selection work. The application reads these capabilities from the card and only offers what it supports.

> Note: none of the cards below has been tested with this application yet. Except for the AX210 (see below), the
> recommendations reflect how the Linux drivers generally behave in access point mode. Check your card with `proxmox/host-check.sh`.

## Requirements

- A **Linux driver with access point (AP) mode via nl80211**: `iw list` must list `AP` under
  *Supported interface modes*. Most in-kernel drivers based on mac80211 qualify.
- For **several SSIDs on one radio**: *valid interface combinations* in `iw list` must allow more than one AP, e.g.
  `#{ AP, mesh point } <= 8`. With `#{ AP } <= 1` only one SSID per radio is possible.
- For **5 GHz**: the 5 GHz channels must not all be marked `no IR` in `iw list` under the host's regulatory domain.
- **2.4 and 5 GHz at the same time** needs two radios: two cards, or one card that shows up as two `phy` devices
  (e.g. some MediaTek MT7915 boards). A single radio uses one band at a time.
- The card must be used **exclusively** by the container while it runs (it is moved into the container).

## Recommendations

| Chipset family (driver) | Typical result | Comment |
|---|---|---|
| MediaTek MT7915 / MT7916 / MT7986 (`mt7915e`) | very good | 802.11ax, several SSIDs per radio, DFS, WPA3. Common on PCIe/M.2 cards made for routers. |
| MediaTek MT7612E / MT7610E (`mt76x2e`, `mt76x0e`) | good | 802.11ac, several SSIDs |
| Qualcomm Atheros AR9xxx (`ath9k`) | good | 802.11n only, but very mature AP support with several SSIDs |
| Qualcomm Atheros QCA988x/QCA99x0 (`ath10k`) | good (firmware-dependent) | 802.11ac; AP and multi-SSID depend on the firmware variant |
| MediaTek MT7921 / MT7922 (`mt7921e`) | limited | AP mode in recent kernels, usually only one SSID; mainly a client card |
| Intel AX200 / AX210 / BE200 (`iwlwifi`) | **not recommended** | Only one SSID; most or all 5 GHz channels are blocked by the card's own regulatory logic (`no IR`). Details for the AX210 below |
| Realtek (various) | **not recommended** | AP support in the in-kernel drivers (`rtw88`, `rtw89`) is limited; out-of-tree drivers often do not support nl80211 AP mode properly |
| Broadcom (`brcmfmac`) | limited | AP mode with firmware restrictions, usually one SSID |

USB adapters with a suitable chipset (e.g. MediaTek MT7612U) also work in principle; the whole USB device is moved
into the container the same way. For a permanent installation an internal PCIe/M.2 card is more robust.

## Intel AX210

Read from the `iw list` output of one real card on Proxmox VE 9.3.1 (2026-12-02, recorded in
`backend/tests/fixtures/helper/iw_list_ax210.txt`). Simulated as `mock/intel-ax210.yaml`. The table lists what the card
**reports**; what was tested in operation follows below it.

| Property | Reported |
|---|---|
| SSIDs | 1 (`#{ AP, P2P-client, P2P-GO } <= 1`) |
| 2.4 GHz | channels 1-13 usable for AP, 20/40 MHz |
| 5 GHz | only channels 149-173 usable for AP (80 MHz on 149-161); 36-140 are `no IR` |
| 6 GHz | 24 channels (5945-6425 MHz) reported, all `no IR`; the rest disabled. Shown as "AP not permitted" ([ADR-006](decisions.md#adr-006-wifi-standards-follow-the-card-6-ghz-is-shown-not-configurable)) |
| DFS | no |
| WPA3 | yes, by the detection rules below |
| Automatic channel selection | yes (survey data available once the interface is up) |
| Maximum transmit power | 22 dBm on all usable channels |
| Regulatory domain (`iw reg get` on the host) | `00` (world) before the first scan; the full output was not sent |
| Setting the country | not possible, as told by the owner: the firmware determines it by scanning and forgets it when the interface goes down ([ADR-005](decisions.md#adr-005-ap-mode-and-regulatory-domain-before-hostapd)) |

### Tested on real hardware

First deployment by the colleague on 2026-12-03 with v0.1.0: privileged LXC container, Alpine Linux 3.24, kernel
7.0.14-30-pve, hostapd 2.11. **Hardware-verified** (by the colleague):

| Item | Result |
|---|---|
| Regulatory domain | found by the firmware after the start sequence (ADR-005): `DE`, source "firmware" |
| One SSID on 2.4 GHz | works; phones connect and get an address from the expected network |
| 5 GHz, channel 149, 80 MHz configured | works; phones connect (the width actually used was not checked) |
| WPA2/WPA3 | works |
| Connected clients page | shows the phones |
| Invalid change | rejected with an explanation; a valid change applies afterwards |
| `rc-service wap-helper restart` | WiFi comes back by itself |
| Second SSID | not possible: the card supports one AP interface (as reported) |
| 40 MHz on 2.4 GHz | hostapd falls back to 20 MHz when neighbouring networks overlap (required by the standard, not a fault) |
| Automatic channel on 5 GHz | **failed** in v0.1.0: hostapd chose DFS channel 128, which the card cannot use; the apply was rolled back correctly. Fixed afterwards by restricting automatic selection to usable channels (not yet re-tested) |
| Container stop and start | **failed**: the helper had renamed the card's interface to `wap0`; the card returned to the host under that name and the container's `lxc.net` entry no longer matched |
| Proxmox host reboot | not tested yet |

**Transmit power on channels 149-173:** Germany allows 25 mW (14 dBm) in 5725-5875 MHz
([Bundesnetzagentur](https://www.bundesnetzagentur.de/allgemeinzuteilungen.html?nn=666514),
[wireless-regdb](https://lists.infradead.org/pipermail/wireless-regdb/2016-April/001001.html)), while the card reports
22 dBm. The application takes the limit from the card and does not enforce the lower value. Set the transmit power on
these channels to at most 14 dBm minus the antenna gain, and check that the rule applies to your use.

Channel permissions come from the card's firmware and can differ by country, firmware and kernel version.

## What the application detects and shows

On the *Radios* page each radio lists its **limitations**, for example "Only one SSID (AP interface) is supported on
this radio", "AP mode is not permitted on any 5 GHz channel", "WPA3 is not supported", "Automatic channel selection
is not supported". Settings that are not possible are not offered.

How the capabilities are detected (from `iw list`, details in [architecture §3](architecture.md#linux-implementation-phase-4)):

| Capability | Source |
|---|---|
| AP mode, number of SSIDs | supported interface modes, valid interface combinations (capped at 16) |
| Bands, channels, power limits | frequency list incl. `disabled`, `no IR`, `radar detection` flags |
| 40/80 MHz | HT40 / VHT capabilities |
| DFS (radar) channels | `radar detect widths` in the interface combinations |
| WPA3 | BIP-CMAC cipher + authentication frames handled by hostapd |
| Automatic channel selection | channel busy times in `iw dev <if> survey dump` |

These rules are heuristics that cover common drivers. If something is detected wrongly on your card, please send the
output of `wap-admin diagnose` and `iw list` (see [troubleshooting.md](troubleshooting.md#what-to-send)).
